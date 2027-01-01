<script lang="ts">
  import { tick, untrack } from "svelte";
  import {
    AlertTriangle,
    ArrowLeft,
    CheckCircle2,
    ExternalLink,
    Plus,
    RefreshCw,
    Search,
  } from "@lucide/svelte";
  import type { FocusTarget } from "#lib/actions/modal-focus.js";
  import { payloadErrorMessage } from "#lib/client-errors.js";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import IsbnScannerModal from "#lib/components/IsbnScannerModal.svelte";
  import { formatLocalIsoDate } from "#lib/reading-history-dates.js";
  import {
    buildCheckBookHref,
    buildReconcilePayload,
    classifyScannedIsbn,
    computeLiveAuditCounts,
    createShelfAuditSessionState,
    DEFAULT_CONTINUOUS_SCAN_COOLDOWN_MS,
    getUnscannedExpectedCopies,
    setMisplacedMoveToShelf,
    shelfAuditCopyKey,
    type ShelfAuditCatalogResponse,
    type ShelfAuditReconcileResult,
    type ShelfAuditScanOutcome,
    type ShelfAuditSessionState,
  } from "#lib/shelf-audit.js";

  type Props = {
    open?: boolean;
    shelfPath: string;
    opener?: Element | null;
    fallback?: FocusTarget | readonly FocusTarget[];
    profileHeaders?: Record<string, string>;
    cooldownMs?: number;
    onClose: () => void;
    onReconciled: (result: ShelfAuditReconcileResult) => void;
    onOpenCheckBook?: (isbn: string) => void;
  };

  let {
    open = false,
    shelfPath,
    opener = undefined,
    fallback = undefined,
    profileHeaders = {},
    cooldownMs = DEFAULT_CONTINUOUS_SCAN_COOLDOWN_MS,
    onClose,
    onReconciled,
    onOpenCheckBook = undefined,
  }: Props = $props();

  let loading = $state(false);
  let loadError = $state("");
  let loadAttempt = $state(0);
  let auditState = $state<ShelfAuditSessionState | null>(null);
  let step = $state<"scan" | "review">("scan");
  let manualIsbn = $state("");
  let manualError = $state("");
  let lastFeedbackMessage = $state("");
  let lastFeedbackOutcome = $state<ShelfAuditScanOutcome | null>(null);
  let feedbackSeq = $state(0);
  let missingCopyKeys = $state<Set<string>>(new Set());
  let pendingCheckBookIsbn = $state<string | null>(null);
  let savePending = $state(false);
  let saveError = $state("");
  let checkBookReturnTrigger: HTMLElement | null = null;

  const liveCounts = $derived(
    auditState ? computeLiveAuditCounts(auditState, missingCopyKeys) : null,
  );
  const unscannedExpected = $derived(
    auditState ? getUnscannedExpectedCopies(auditState) : [],
  );
  const pendingChangeCount = $derived.by(() => {
    if (!auditState) return 0;
    return (
      auditState.matched.length +
      auditState.misplaced.length +
      missingCopyKeys.size
    );
  });
  const pendingCheckBookCount = $derived(
    pendingChangeCount + (auditState?.uncataloged.length ?? 0),
  );

  function resetSession() {
    loading = false;
    loadError = "";
    auditState = null;
    step = "scan";
    manualIsbn = "";
    manualError = "";
    lastFeedbackMessage = "";
    lastFeedbackOutcome = null;
    feedbackSeq = 0;
    missingCopyKeys = new Set();
    pendingCheckBookIsbn = null;
    checkBookReturnTrigger = null;
    savePending = false;
    saveError = "";
  }

  function keepFocusInDialog(preferredTarget?: HTMLElement | null) {
    const dialog =
      typeof document !== "undefined"
        ? document.getElementById("shelf-audit-dialog")
        : null;
    if (!dialog) return;
    if (
      preferredTarget &&
      preferredTarget.isConnected &&
      dialog.contains(preferredTarget)
    ) {
      preferredTarget.focus({ preventScroll: true });
      return;
    }
    const fallbackTarget =
      dialog.querySelector<HTMLElement>("[data-modal-initial-focus]") ?? dialog;
    fallbackTarget.focus({ preventScroll: true });
  }

  function retryCatalogLoad() {
    if (loading) return;
    loading = true;
    loadError = "";
    keepFocusInDialog();
    loadAttempt += 1;
  }

  async function focusPendingCheckBookGuard() {
    await tick();
    const dialog =
      typeof document !== "undefined"
        ? document.getElementById("shelf-audit-dialog")
        : null;
    const keepButton = dialog?.querySelector<HTMLElement>(
      "[data-shelf-audit-check-book-keep]",
    );
    keepFocusInDialog(keepButton);
  }

  function dismissCheckBookGuard() {
    pendingCheckBookIsbn = null;
    const trigger = checkBookReturnTrigger;
    checkBookReturnTrigger = null;
    keepFocusInDialog(trigger);
  }

  function confirmDiscardAndOpenCheckBook() {
    const isbn = pendingCheckBookIsbn;
    if (!isbn || savePending || !onOpenCheckBook) return;
    pendingCheckBookIsbn = null;
    checkBookReturnTrigger = null;
    onOpenCheckBook(isbn);
  }

  $effect(() => {
    if (pendingCheckBookCount === 0 && pendingCheckBookIsbn !== null) {
      pendingCheckBookIsbn = null;
      checkBookReturnTrigger = null;
    }
  });

  function announceFeedback(
    message: string,
    outcome: ShelfAuditScanOutcome | null,
  ) {
    lastFeedbackMessage = message;
    lastFeedbackOutcome = outcome;
    feedbackSeq += 1;
  }

  $effect(() => {
    if (!open) {
      untrack(() => resetSession());
      return;
    }
    const targetPath = shelfPath.trim();
    if (!targetPath) return;
    void loadAttempt;

    const controller = new AbortController();
    untrack(() => {
      resetSession();
      loading = true;
    });

    void (async () => {
      try {
        const response = await fetch(
          `/api/shelf-audit/catalog?shelf_path=${encodeURIComponent(targetPath)}`,
          {
            method: "GET",
            headers: { ...profileHeaders },
            signal: controller.signal,
          },
        );
        const payload = (await response.json().catch(() => ({}))) as Partial<
          ShelfAuditCatalogResponse
        > & { message?: string; detail?: string };
        if (controller.signal.aborted) return;
        if (!response.ok) {
          throw new Error(
            payloadErrorMessage(
              payload,
              "Shelf audit catalog could not be loaded.",
            ),
          );
        }
        const catalog: ShelfAuditCatalogResponse = {
          shelf_path: payload.shelf_path ?? targetPath,
          expected_copies: Array.isArray(payload.expected_copies)
            ? payload.expected_copies
            : [],
          other_copies: Array.isArray(payload.other_copies)
            ? payload.other_copies
            : [],
        };
        auditState = createShelfAuditSessionState(catalog);
      } catch (error) {
        if (controller.signal.aborted) return;
        loadError =
          error instanceof Error
            ? error.message
            : "Shelf audit catalog could not be loaded.";
      } finally {
        if (!controller.signal.aborted) {
          loading = false;
        }
      }
    })();

    return () => {
      controller.abort();
    };
  });

  function processScannedIsbn(rawIsbn: string) {
    if (!auditState) return;
    manualError = "";
    const result = classifyScannedIsbn(auditState, rawIsbn);
    if (!result.ok) {
      manualError = result.error;
      announceFeedback(result.error, null);
      return;
    }
    auditState = result.nextState;
    if (result.outcome === "matched" && result.copy) {
      const key = shelfAuditCopyKey(result.copy);
      if (missingCopyKeys.has(key)) {
        const nextMissing = new Set(missingCopyKeys);
        nextMissing.delete(key);
        missingCopyKeys = nextMissing;
      }
    }
    announceFeedback(result.message, result.outcome);
  }

  function handleManualSubmit(event: SubmitEvent) {
    event.preventDefault();
    if (!manualIsbn.trim() || !auditState) return;
    const raw = manualIsbn.trim();
    const result = classifyScannedIsbn(auditState, raw);
    if (!result.ok) {
      manualError = result.error;
      announceFeedback(result.error, null);
      return;
    }
    manualIsbn = "";
    manualError = "";
    auditState = result.nextState;
    if (result.outcome === "matched" && result.copy) {
      const key = shelfAuditCopyKey(result.copy);
      if (missingCopyKeys.has(key)) {
        const nextMissing = new Set(missingCopyKeys);
        nextMissing.delete(key);
        missingCopyKeys = nextMissing;
      }
    }
    announceFeedback(result.message, result.outcome);
  }

  function toggleMisplacedMove(key: string, checked: boolean) {
    if (!auditState) return;
    auditState = setMisplacedMoveToShelf(auditState, key, checked);
  }

  function toggleMissingCopy(key: string, checked: boolean) {
    const next = new Set(missingCopyKeys);
    if (checked) {
      next.add(key);
    } else {
      next.delete(key);
    }
    missingCopyKeys = next;
  }

  function selectAllMissing(checked: boolean) {
    if (!checked) {
      missingCopyKeys = new Set();
      return;
    }
    missingCopyKeys = new Set(
      unscannedExpected.map((copy) => shelfAuditCopyKey(copy)),
    );
  }

  function handleCheckUncataloged(event: MouseEvent, isbn: string) {
    if (savePending) {
      event.preventDefault();
      return;
    }
    if (!onOpenCheckBook) return;
    if (
      event.button !== 0 ||
      event.metaKey ||
      event.ctrlKey ||
      event.shiftKey ||
      event.altKey
    ) {
      return;
    }
    event.preventDefault();
    if (pendingCheckBookCount > 0) {
      checkBookReturnTrigger =
        event.currentTarget instanceof HTMLElement ? event.currentTarget : null;
      pendingCheckBookIsbn = isbn;
      void focusPendingCheckBookGuard();
      return;
    }
    onOpenCheckBook(isbn);
  }

  async function submitReconcile() {
    if (savePending || !auditState) return;
    pendingCheckBookIsbn = null;
    checkBookReturnTrigger = null;
    const payload = buildReconcilePayload(auditState, {
      missingCopyKeys,
      verifiedAt: formatLocalIsoDate(),
    });
    if (payload.items.length === 0) {
      onClose();
      return;
    }

    savePending = true;
    saveError = "";
    try {
      const response = await fetch("/api/shelf-audit/reconcile", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify(payload),
      });
      const result = (await response.json().catch(() => ({}))) as Partial<
        ShelfAuditReconcileResult
      > & { message?: string; detail?: string };
      if (!response.ok) {
        throw new Error(
          payloadErrorMessage(result, "Shelf audit changes could not be saved."),
        );
      }
      onReconciled({
        shelf_path: result.shelf_path ?? payload.shelf_path,
        verified_at: result.verified_at ?? payload.verified_at,
        verified_count: Number(result.verified_count ?? 0),
        moved_count: Number(result.moved_count ?? 0),
        missing_count: Number(result.missing_count ?? 0),
        total_updated: Number(result.total_updated ?? 0),
        updated_reads: Array.isArray(result.updated_reads)
          ? result.updated_reads
          : [],
        updated_candidates: Array.isArray(result.updated_candidates)
          ? result.updated_candidates
          : [],
      });
      onClose();
    } catch (error) {
      saveError =
        error instanceof Error
          ? error.message
          : "Shelf audit changes could not be saved.";
    } finally {
      savePending = false;
    }
  }
</script>

<IsbnScannerModal
  {open}
  mode="continuous"
  {cooldownMs}
  pauseCamera={step === "review" || loading || Boolean(loadError) || !auditState}
  {opener}
  {fallback}
  restoreFocus={true}
  dialogId="shelf-audit-dialog"
  title={step === "review" ? `Review audit: ${shelfPath}` : `Scan shelf: ${shelfPath}`}
  description={step === "review"
    ? "Review scanned books, confirm shelf moves, and choose any unscanned copies to mark missing."
    : "Scan books continuously or enter an ISBN manually. Nothing is saved until you submit the review step."}
  closeAriaLabel="Close shelf audit scanner"
  dialogClass="relative isolate max-h-[min(52rem,calc(100dvh-2rem))] w-[min(42rem,calc(100vw-2rem))] rounded-[2rem] border border-surface-300-700/60 preset-filled-surface-50-950 shadow-2xl shadow-surface-950/60 [@media(min-height:28rem)]:flex [@media(min-height:28rem)]:flex-col [@media(min-height:28rem)]:overflow-y-hidden"
  statusFeedback={lastFeedbackMessage}
  statusFeedbackSeq={feedbackSeq}
  onDetected={processScannedIsbn}
  onClose={() => onClose()}
>
  {#if loading}
    <div
      data-shelf-audit-loading
      class="flex items-center justify-center gap-2 rounded-2xl border border-surface-200-800 bg-surface-500/5 p-6 text-sm text-surface-700-300"
    >
      <RefreshCw size={16} class="animate-spin motion-reduce:animate-none" aria-hidden="true" />
      <span>Loading books for “{shelfPath}”…</span>
    </div>
  {:else if loadError}
    <div
      data-shelf-audit-error
      class="flex flex-col items-start gap-3 rounded-2xl border border-surface-200-800 bg-surface-500/5 p-4"
    >
      <InlineAlert size="sm" message={loadError} />
      <button
        type="button"
        data-shelf-audit-retry
        disabled={loading}
        class="btn btn-sm btn-reflow min-h-10 gap-1.5 preset-filled-primary-500"
        onclick={retryCatalogLoad}
      >
        <RefreshCw size={14} aria-hidden="true" />
        <span>Try again</span>
      </button>
    </div>
  {:else if auditState && liveCounts}
    <div
      data-shelf-audit-summary
      class="grid grid-cols-2 gap-2 rounded-2xl border border-surface-200-800 bg-surface-500/10 p-3 text-xs sm:grid-cols-4"
    >
      <div class="rounded-xl bg-surface-50-950/80 px-2.5 py-2">
        <p class="text-[11px] text-surface-600-400">Verified</p>
        <p
          data-shelf-audit-count-verified
          class="text-base font-semibold text-success-700-300 tabular-nums"
        >
          {liveCounts.verified}
        </p>
      </div>
      <div class="rounded-xl bg-surface-50-950/80 px-2.5 py-2">
        <p class="text-[11px] text-surface-600-400">Remaining</p>
        <p
          data-shelf-audit-count-remaining
          class="text-base font-semibold text-surface-950-50 tabular-nums"
        >
          {liveCounts.remainingUnverified}
        </p>
      </div>
      <div class="rounded-xl bg-surface-50-950/80 px-2.5 py-2">
        <p class="text-[11px] text-surface-600-400">Misplaced</p>
        <p
          data-shelf-audit-count-misplaced
          class="text-base font-semibold text-warning-700-300 tabular-nums"
        >
          {liveCounts.misplaced}
        </p>
      </div>
      <div class="rounded-xl bg-surface-50-950/80 px-2.5 py-2">
        <p class="text-[11px] text-surface-600-400">Uncataloged</p>
        <p
          data-shelf-audit-count-uncataloged
          class="text-base font-semibold text-secondary-700-300 tabular-nums"
        >
          {liveCounts.uncataloged}
        </p>
      </div>
    </div>

    {#if lastFeedbackMessage && step === "scan"}
      <div
        data-shelf-audit-feedback={lastFeedbackOutcome ?? "info"}
        class={`flex items-center gap-2 rounded-xl border px-3 py-2 text-xs font-medium ${
          lastFeedbackOutcome === "matched"
            ? "border-success-500/40 bg-success-500/10 text-success-800-200"
            : lastFeedbackOutcome === "misplaced"
              ? "border-warning-500/40 bg-warning-500/10 text-warning-800-200"
              : lastFeedbackOutcome === "uncataloged"
                ? "border-secondary-500/40 bg-secondary-500/10 text-secondary-800-200"
                : "border-surface-300-700 bg-surface-500/10 text-surface-800-200"
        }`}
      >
        {#if lastFeedbackOutcome === "matched"}
          <CheckCircle2 size={15} class="shrink-0" aria-hidden="true" />
        {:else if lastFeedbackOutcome === "misplaced"}
          <AlertTriangle size={15} class="shrink-0" aria-hidden="true" />
        {:else}
          <Search size={15} class="shrink-0" aria-hidden="true" />
        {/if}
        <span class="min-w-0 flex-1">{lastFeedbackMessage}</span>
      </div>
    {/if}

    {#if pendingCheckBookIsbn}
      <div data-shelf-audit-check-book-guard>
        <InlineAlert tone="warning" size="sm">
          <div class="space-y-2.5">
            <p class="font-semibold">
              You have {pendingCheckBookCount} unsaved scan or audit {pendingCheckBookCount === 1
                ? "change"
                : "changes"} in this shelf audit.
            </p>
            <p>
              Opening ISBN <span class="font-mono font-medium">{pendingCheckBookIsbn}</span> in Sources here will close this audit and discard your unsaved scans.
            </p>
            <div class="flex flex-wrap items-center gap-2 pt-0.5">
              <a
                href={buildCheckBookHref(pendingCheckBookIsbn)}
                target="_blank"
                rel="noopener noreferrer"
                data-shelf-audit-check-book-new-tab
                class="btn btn-xs btn-reflow min-h-9 gap-1 preset-tonal-surface"
              >
                <ExternalLink size={12} aria-hidden="true" />
                <span>Open in new tab</span>
              </a>
              <button
                type="button"
                data-shelf-audit-check-book-discard
                disabled={savePending}
                class="btn btn-xs btn-reflow min-h-9 preset-filled-warning-500"
                onclick={confirmDiscardAndOpenCheckBook}
              >
                Discard &amp; open Sources
              </button>
              <button
                type="button"
                data-shelf-audit-check-book-keep
                class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
                onclick={dismissCheckBookGuard}
              >
                Keep auditing
              </button>
            </div>
          </div>
        </InlineAlert>
      </div>
    {/if}

    {#if step === "scan"}
      <form
        data-shelf-audit-manual-form
        class="flex flex-wrap items-end gap-2 rounded-2xl border border-surface-200-800 bg-surface-500/5 p-3"
        onsubmit={handleManualSubmit}
      >
        <label class="block min-w-[min(100%,14rem)] flex-1 text-xs font-medium text-surface-800-200">
          <span>Manual ISBN entry (for damaged barcodes or no camera)</span>
          <input
            type="text"
            inputmode="text"
            autocomplete="off"
            data-shelf-audit-manual-input
            placeholder="9780441172719 or 0441172717"
            bind:value={manualIsbn}
            class="input mt-1 min-h-10 w-full rounded-lg px-2.5 py-1.5 text-xs"
          />
        </label>
        <button
          type="submit"
          data-shelf-audit-manual-submit
          class="btn btn-sm btn-reflow min-h-10 gap-1 preset-tonal-primary"
        >
          <Plus size={14} aria-hidden="true" />
          <span>Add ISBN</span>
        </button>
        {#if manualError}
          <div class="w-full">
            <InlineAlert size="sm" message={manualError} />
          </div>
        {/if}
      </form>

      {#if auditState.misplaced.length > 0}
        <section
          data-shelf-audit-misplaced-section
          aria-label="Misplaced books"
          class="space-y-2 rounded-2xl border border-warning-500/35 bg-warning-500/5 p-3"
        >
          <h3 class="text-xs font-semibold text-warning-800-200">
            Misplaced from another shelf ({auditState.misplaced.length})
          </h3>
          <ul class="space-y-2">
            {#each auditState.misplaced as entry (entry.key)}
              <li
                data-shelf-audit-misplaced-item={entry.isbn}
                class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-surface-200-800 bg-surface-50-950/90 px-3 py-2 text-xs"
              >
                <div class="min-w-0 flex-1">
                  <p class="truncate font-semibold text-surface-950-50">
                    {entry.copy.title}
                  </p>
                  <p class="truncate text-surface-700-300">
                    Recorded on: {entry.copy.shelf_location ?? "Unassigned"}
                  </p>
                </div>
                <label class="flex min-h-9 cursor-pointer items-center gap-2 text-xs font-medium text-surface-900-100">
                  <input
                    type="checkbox"
                    class="checkbox"
                    data-shelf-audit-move-toggle={entry.isbn}
                    checked={entry.moveToShelf}
                    onchange={(event) =>
                      toggleMisplacedMove(entry.key, event.currentTarget.checked)}
                  />
                  <span>Move to “{shelfPath}”</span>
                </label>
              </li>
            {/each}
          </ul>
        </section>
      {/if}

      {#if auditState.uncataloged.length > 0}
        <section
          data-shelf-audit-uncataloged-section
          aria-label="Uncataloged ISBNs"
          class="space-y-2 rounded-2xl border border-secondary-500/35 bg-secondary-500/5 p-3"
        >
          <h3 class="text-xs font-semibold text-secondary-800-200">
            Uncataloged ISBNs ({auditState.uncataloged.length})
          </h3>
          <ul class="space-y-1.5">
            {#each auditState.uncataloged as isbn (isbn)}
              <li
                data-shelf-audit-uncataloged-item={isbn}
                class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-surface-200-800 bg-surface-50-950/90 px-3 py-2 text-xs"
              >
                <span class="font-mono font-medium text-surface-950-50">{isbn}</span>
                <a
                  href={buildCheckBookHref(isbn)}
                  data-shelf-audit-check-book-link={isbn}
                  class="btn btn-xs btn-reflow min-h-8 gap-1 preset-tonal-secondary"
                  onclick={(event) => handleCheckUncataloged(event, isbn)}
                >
                  <ExternalLink size={12} aria-hidden="true" />
                  <span>Check a book in Sources</span>
                </a>
              </li>
            {/each}
          </ul>
        </section>
      {/if}

      {#if auditState.matched.length > 0}
        <section
          data-shelf-audit-matched-section
          aria-label="Verified on shelf"
          class="space-y-1.5 rounded-2xl border border-success-500/30 bg-success-500/5 p-3"
        >
          <h3 class="text-xs font-semibold text-success-800-200">
            Verified on “{shelfPath}” ({auditState.matched.length})
          </h3>
          <ul class="max-h-36 space-y-1 overflow-y-auto text-xs">
            {#each auditState.matched as entry (entry.key)}
              <li
                data-shelf-audit-matched-item={entry.isbn}
                class="flex items-center justify-between gap-2 rounded-lg bg-surface-50-950/80 px-2.5 py-1.5"
              >
                <span class="truncate font-medium text-surface-950-50">
                  {entry.copy.title}
                </span>
                <span class="shrink-0 font-mono text-[11px] text-surface-600-400">
                  {entry.isbn}
                </span>
              </li>
            {/each}
          </ul>
        </section>
      {/if}
    {:else}
      <!-- Review & save step -->
      <div data-shelf-audit-review class="space-y-4">
        {#if saveError}
          <InlineAlert size="sm" message={saveError} />
        {/if}

        <div class="rounded-2xl border border-surface-200-800 bg-surface-500/5 p-3 text-xs text-surface-800-200">
          <p class="font-semibold text-surface-950-50">
            Projected shelf audit summary after saving
          </p>
          <p class="mt-1">
            <span class="font-medium text-success-700-300">
              {liveCounts.projectedSummary.present} verified
            </span>
            · {liveCounts.projectedSummary.unverified} unverified ·
            <span class="font-medium text-warning-700-300">
              {liveCounts.projectedSummary.missing} missing
            </span>
            ({liveCounts.projectedSummary.total} total)
          </p>
        </div>

        {#if auditState.misplaced.length > 0}
          <section class="space-y-2 rounded-2xl border border-warning-500/35 bg-warning-500/5 p-3">
            <h3 class="text-xs font-semibold text-warning-800-200">
              Misplaced books ({auditState.misplaced.length})
            </h3>
            <ul class="space-y-1.5">
              {#each auditState.misplaced as entry (entry.key)}
                <li class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-surface-200-800 bg-surface-50-950/90 px-3 py-2 text-xs">
                  <div class="min-w-0 flex-1">
                    <p class="truncate font-semibold text-surface-950-50">{entry.copy.title}</p>
                    <p class="truncate text-surface-700-300">
                      Recorded on: {entry.copy.shelf_location ?? "Unassigned"}
                    </p>
                  </div>
                  <label class="flex min-h-9 cursor-pointer items-center gap-2 text-xs font-medium text-surface-900-100">
                    <input
                      type="checkbox"
                      class="checkbox"
                      data-shelf-audit-review-move-toggle={entry.isbn}
                      checked={entry.moveToShelf}
                      onchange={(event) =>
                        toggleMisplacedMove(entry.key, event.currentTarget.checked)}
                    />
                    <span>Move to “{shelfPath}”</span>
                  </label>
                </li>
              {/each}
            </ul>
          </section>
        {/if}

        <section
          data-shelf-audit-unscanned-section
          aria-label="Unscanned copies on shelf"
          class="space-y-2 rounded-2xl border border-surface-300-700/70 bg-surface-500/5 p-3"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h3 class="text-xs font-semibold text-surface-950-50">
              Not scanned on “{shelfPath}” ({unscannedExpected.length})
            </h3>
            {#if unscannedExpected.length > 0}
              <div class="flex items-center gap-1.5">
                <button
                  type="button"
                  data-shelf-audit-mark-all-missing
                  class="btn btn-xs btn-reflow min-h-8 preset-tonal-warning"
                  onclick={() => selectAllMissing(true)}
                >
                  Mark all missing
                </button>
                {#if missingCopyKeys.size > 0}
                  <button
                    type="button"
                    data-shelf-audit-clear-missing
                    class="btn btn-xs btn-reflow min-h-8 preset-tonal-surface"
                    onclick={() => selectAllMissing(false)}
                  >
                    Clear selection
                  </button>
                {/if}
              </div>
            {/if}
          </div>

          {#if unscannedExpected.length === 0}
            <p class="text-xs text-success-700-300">
              Every expected copy on this shelf was scanned!
            </p>
          {:else}
            <p class="text-xs text-surface-700-300">
              Select any unscanned copies to mark as missing when saving.
            </p>
            <ul class="max-h-56 space-y-1.5 overflow-y-auto">
              {#each unscannedExpected as copy (shelfAuditCopyKey(copy))}
                {const key = $derived(shelfAuditCopyKey(copy))}
                <li
                  data-shelf-audit-unscanned-item={key}
                  class="flex items-center justify-between gap-2 rounded-xl border border-surface-200-800 bg-surface-50-950/90 px-3 py-2 text-xs"
                >
                  <label class="flex min-h-8 min-w-0 flex-1 cursor-pointer items-center gap-2.5">
                    <input
                      type="checkbox"
                      class="checkbox shrink-0"
                      data-shelf-audit-missing-checkbox={key}
                      checked={missingCopyKeys.has(key)}
                      onchange={(event) =>
                        toggleMissingCopy(key, event.currentTarget.checked)}
                    />
                    <span class="min-w-0 flex-1">
                      <span class="block truncate font-medium text-surface-950-50">
                        {copy.title}
                      </span>
                      <span class="block truncate text-[11px] text-surface-600-400">
                        {copy.author || "Unknown author"}
                        {#if copy.isbn13}
                          · {copy.isbn13}
                        {:else}
                          · No ISBN on record
                        {/if}
                      </span>
                    </span>
                  </label>
                  <span class="shrink-0 text-[11px] text-surface-600-400">
                    {missingCopyKeys.has(key) ? "Will mark missing" : "Leave unchanged"}
                  </span>
                </li>
              {/each}
            </ul>
          {/if}
        </section>

        {#if auditState.uncataloged.length > 0}
          <section class="space-y-2 rounded-2xl border border-secondary-500/35 bg-secondary-500/5 p-3">
            <h3 class="text-xs font-semibold text-secondary-800-200">
              Uncataloged ISBNs ({auditState.uncataloged.length})
            </h3>
            <ul class="space-y-1.5">
              {#each auditState.uncataloged as isbn (isbn)}
                <li class="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-surface-200-800 bg-surface-50-950/90 px-3 py-2 text-xs">
                  <span class="font-mono font-medium text-surface-950-50">{isbn}</span>
                  <a
                    href={buildCheckBookHref(isbn)}
                    data-shelf-audit-review-check-book-link={isbn}
                    class="btn btn-xs btn-reflow min-h-8 gap-1 preset-tonal-secondary"
                    onclick={(event) => handleCheckUncataloged(event, isbn)}
                  >
                    <ExternalLink size={12} aria-hidden="true" />
                    <span>Check a book in Sources</span>
                  </a>
                </li>
              {/each}
            </ul>
          </section>
        {/if}
      </div>
    {/if}
  {/if}

  {#snippet footer()}
    {#if step === "review"}
      <button
        type="button"
        data-shelf-audit-back
        class="btn btn-reflow min-h-11 gap-1.5 preset-tonal-surface sm:mr-auto"
        onclick={() => {
          if (!savePending) {
            saveError = "";
            step = "scan";
          }
        }}
      >
        <ArrowLeft size={15} aria-hidden="true" />
        <span>Back to scanning</span>
      </button>
      <button
        type="button"
        data-shelf-audit-cancel
        class="btn btn-reflow min-h-11 preset-tonal-surface"
        onclick={() => {
          if (!savePending) onClose();
        }}
      >
        Cancel
      </button>
      <button
        type="button"
        data-shelf-audit-save
        data-pending-trigger
        aria-disabled={savePending}
        aria-busy={savePending}
        class="btn btn-reflow min-h-11 gap-1.5 preset-filled-primary-500"
        onclick={() => void submitReconcile()}
      >
        {#if savePending}
          <RefreshCw size={15} class="animate-spin motion-reduce:animate-none" aria-hidden="true" />
        {/if}
        <span>
          {pendingChangeCount > 0
            ? `Save audit (${pendingChangeCount} ${pendingChangeCount === 1 ? "update" : "updates"})`
            : "Finish without changes"}
        </span>
      </button>
    {:else}
      <button
        type="button"
        data-shelf-audit-cancel
        class="btn btn-reflow min-h-11 preset-tonal-surface"
        onclick={() => onClose()}
      >
        Cancel
      </button>
      <button
        type="button"
        data-shelf-audit-review-trigger
        disabled={loading || Boolean(loadError) || !auditState}
        class="btn btn-reflow min-h-11 preset-filled-primary-500"
        onclick={() => {
          saveError = "";
          step = "review";
        }}
      >
        Review &amp; save
      </button>
    {/if}
  {/snippet}
</IsbnScannerModal>
