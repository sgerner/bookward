<script lang="ts">
  import { tick } from "svelte";
  import { LoaderCircle, RefreshCw, X } from "@lucide/svelte";
  import {
    resolveFocusTarget,
    type FocusTarget,
  } from "#lib/actions/modal-focus.js";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";
  import {
    captureRetryFocusContext,
    parkRetryFocusTarget,
    reconcileRetryFocusAfterUpdate,
    type RetryFocusContext,
  } from "#lib/pending-focus.js";
  import {
    createEmptyLoanLedgerResponse,
    formatLoanBadgeText,
    formatLoanDueText,
    normalizeBookLoan,
    normalizeLoanLedgerResponse,
    type BookLoan,
    type LoanDirection,
    type LoanLedgerItem,
    type LoanLedgerResponse,
    type LoanLedgerSummary,
    type LoanStatusFilter,
  } from "#lib/book-loans.js";

  export type LendingLedgerMutationEvent = {
    item: LoanLedgerItem;
    action: "return" | "checkout";
    candidateId: number | null;
    readId: number | null;
    activeLoan: BookLoan | null;
  };

  const STATUS_OPTIONS: ReadonlyArray<{
    value: LoanStatusFilter;
    label: string;
  }> = [
    { value: "active", label: "Active" },
    { value: "returned", label: "Returned" },
    { value: "all", label: "All" },
  ];

  const DIRECTION_OPTIONS: ReadonlyArray<{
    value: "" | LoanDirection;
    label: string;
  }> = [
    { value: "", label: "All directions" },
    { value: "lent", label: "Lent out" },
    { value: "borrowed", label: "Borrowed" },
    { value: "hold", label: "Library holds" },
  ];

  let {
    open = false,
    opener = null,
    profileHeaders = {},
    onClose,
    onSelectBook,
    onLoanMutated,
    onSummaryLoaded,
  }: {
    open: boolean;
    opener?: Element | null;
    profileHeaders?: Record<string, string>;
    onClose: () => void;
    onSelectBook: (item: LoanLedgerItem) => void;
    onLoanMutated?: (event: LendingLedgerMutationEvent) => void;
    onSummaryLoaded?: (summary: LoanLedgerSummary) => void;
  } = $props();

  const titleId = "lending-ledger-modal-title";

  let statusFilter = $state<LoanStatusFilter>("active");
  let directionFilter = $state<"" | LoanDirection>("");
  let counterpartyFilter = $state("");
  let overdueOnly = $state(false);

  let response = $state<LoanLedgerResponse>(createEmptyLoanLedgerResponse());
  let loading = $state(false);
  let errorMessage = $state("");
  let actionAnnouncement = $state("");
  let actionError = $state("");
  let rowErrors = $state<Record<number, string>>({});
  let pendingLoanIds = $state<Set<number>>(new Set());
  let refreshSeq = $state(0);
  let fetchSeq = 0;
  let modalContentEl = $state<HTMLDivElement | null>(null);
  let closeButton = $state<HTMLButtonElement | null>(null);

  type PendingMutationFocus = {
    itemId: number;
    action: "return" | "checkout";
    rowIndex: number;
    hadFocus: boolean;
  };
  let pendingMutationFocus: PendingMutationFocus | null = null;
  let pendingRetryFocus: RetryFocusContext | null = null;

  const summary = $derived(response.summary);
  const counterparties = $derived(response.counterparties);
  const items = $derived(response.items);
  const hasActiveFilters = $derived(
    statusFilter !== "active" ||
      directionFilter !== "" ||
      counterpartyFilter !== "" ||
      overdueOnly,
  );

  const statusAnnouncement = $derived.by(() => {
    if (!open) return "";
    if (actionError) return actionError;
    if (errorMessage) return errorMessage;
    if (actionAnnouncement) return actionAnnouncement;
    if (loading) return "Loading lending ledger…";
    if (items.length === 0) return "No matching loans.";
    return `${items.length} ${items.length === 1 ? "loan" : "loans"} shown.`;
  });

  function buildLoansQueryPath(): string {
    const params = new URLSearchParams();
    params.set("status", statusFilter);
    if (directionFilter) {
      params.set("direction", directionFilter);
    }
    if (counterpartyFilter) {
      params.set("counterparty", counterpartyFilter);
    }
    if (overdueOnly) {
      params.set("overdue_only", "true");
    }
    return `/api/loans?${params.toString()}`;
  }

  function canMutateLoan(item: LoanLedgerItem): boolean {
    return (
      item.is_active &&
      item.book_scope !== "orphaned" &&
      (item.read_id !== null || item.candidate_id !== null)
    );
  }

  function loanActionEndpoint(
    item: LoanLedgerItem,
    action: "return" | "checkout",
  ): string | null {
    if (item.book_scope === "history" && item.read_id !== null) {
      return `/api/reading-history/${item.read_id}/loan/${action}`;
    }
    if (item.candidate_id !== null) {
      return `/api/recommendations/${item.candidate_id}/loan/${action}`;
    }
    if (item.read_id !== null) {
      return `/api/reading-history/${item.read_id}/loan/${action}`;
    }
    return null;
  }

  function setStatus(next: LoanStatusFilter) {
    statusFilter = next;
    if (next === "returned" && overdueOnly) {
      overdueOnly = false;
    }
    actionAnnouncement = "";
    actionError = "";
  }

  function toggleOverdueOnly() {
    const next = !overdueOnly;
    overdueOnly = next;
    if (next && statusFilter === "returned") {
      statusFilter = "active";
    }
    actionAnnouncement = "";
    actionError = "";
  }

  function getDialogElement(): HTMLElement | null {
    return modalContentEl?.closest("dialog") ?? modalContentEl;
  }

  function hasDialogFocus(): boolean {
    if (typeof document === "undefined") return false;
    const active = document.activeElement;
    if (!active) return false;
    const dialogEl = modalContentEl?.closest("dialog");
    return Boolean(
      dialogEl ? dialogEl.contains(active) : modalContentEl?.contains(active),
    );
  }

  function isFocusInsideDialog(): boolean {
    if (typeof document === "undefined") return false;
    const active = document.activeElement;
    if (!active) return false;
    const dialogEl = modalContentEl?.closest("dialog");
    const activeIsDisabled =
      active instanceof HTMLElement && active.matches(":disabled");
    if (activeIsDisabled) return false;
    return Boolean(
      dialogEl
        ? dialogEl.contains(active) && active !== dialogEl
        : modalContentEl?.contains(active),
    );
  }

  async function restoreFocusAfterMutation(
    context: PendingMutationFocus,
    expectedSeq: number,
  ) {
    await tick();
    if (
      !open ||
      expectedSeq !== fetchSeq ||
      !context.hadFocus ||
      typeof document === "undefined"
    ) {
      return;
    }
    if (isFocusInsideDialog()) return;

    const searchRoot = getDialogElement();
    const candidates: FocusTarget[] = [];
    const mutatedRowStillVisible = items.some(
      (entry) => entry.id === context.itemId,
    );
    if (mutatedRowStillVisible) {
      if (context.action === "checkout") {
        candidates.push(
          `[data-ledger-return="${context.itemId}"]`,
          `[data-ledger-open="${context.itemId}"]`,
          `[data-ledger-book-title="${context.itemId}"]`,
        );
      } else {
        candidates.push(
          `[data-ledger-open="${context.itemId}"]`,
          `[data-ledger-book-title="${context.itemId}"]`,
        );
      }
    } else {
      const adjacentItem =
        items[context.rowIndex] ?? items[context.rowIndex - 1] ?? null;
      if (adjacentItem) {
        if (context.action === "checkout") {
          candidates.push(
            `[data-ledger-checkout="${adjacentItem.id}"]`,
            `[data-ledger-return="${adjacentItem.id}"]`,
            `[data-ledger-open="${adjacentItem.id}"]`,
            `[data-ledger-book-title="${adjacentItem.id}"]`,
          );
        } else {
          candidates.push(
            `[data-ledger-return="${adjacentItem.id}"]`,
            `[data-ledger-checkout="${adjacentItem.id}"]`,
            `[data-ledger-open="${adjacentItem.id}"]`,
            `[data-ledger-book-title="${adjacentItem.id}"]`,
          );
        }
      }
    }
    candidates.push(
      "[data-ledger-reset-filters]",
      '[data-ledger-status="active"]',
      closeButton,
    );
    resolveFocusTarget(candidates, searchRoot ?? undefined)?.focus({
      preventScroll: true,
    });
  }

  async function restoreFocusAfterMutationError(
    context: PendingMutationFocus,
    expectedSeq: number,
  ) {
    await tick();
    if (
      !open ||
      expectedSeq !== fetchSeq ||
      !context.hadFocus ||
      typeof document === "undefined"
    ) {
      return;
    }
    if (isFocusInsideDialog()) return;
    resolveFocusTarget(
      ["[data-ledger-retry]", closeButton, '[data-ledger-status="active"]'],
      getDialogElement() ?? undefined,
    )?.focus({ preventScroll: true });
  }

  async function reconcileRetryFocus(
    context: RetryFocusContext,
    outcome: "ready" | "error",
    expectedSeq: number,
  ) {
    await tick();
    if (!open || expectedSeq !== fetchSeq) return;
    reconcileRetryFocusAfterUpdate({
      context,
      outcome,
      retryTargets: [
        "[data-ledger-retry]",
        closeButton,
        '[data-ledger-status="active"]',
      ],
      recoveryTargets: [
        "[data-ledger-return]",
        "[data-ledger-checkout]",
        "[data-ledger-open]",
        "[data-ledger-book-title]",
        "[data-ledger-reset-filters]",
        '[data-ledger-status="active"]',
        closeButton,
      ],
      scope: getDialogElement(),
    });
  }

  function resetFilters() {
    const scope = getDialogElement();
    const active = typeof document !== "undefined" ? document.activeElement : null;
    if (
      active instanceof Element &&
      active.closest("[data-ledger-reset-filters]") !== null
    ) {
      resolveFocusTarget(
        ['[data-ledger-status="active"]', closeButton],
        scope ?? undefined,
      )?.focus({ preventScroll: true });
    }
    statusFilter = "active";
    directionFilter = "";
    counterpartyFilter = "";
    overdueOnly = false;
    actionAnnouncement = "";
    actionError = "";
  }

  function retryLoad() {
    const scope = getDialogElement();
    const context = captureRetryFocusContext({ scope });
    pendingRetryFocus = context;
    if (context.hadFocusBeforeRetry) {
      const parkedTarget = resolveFocusTarget(
        [closeButton, '[data-ledger-status="active"]'],
        scope ?? undefined,
      );
      if (parkedTarget) {
        parkedTarget.focus({ preventScroll: true });
        context.parkedTarget = parkedTarget;
      }
    }
    errorMessage = "";
    refreshSeq += 1;
  }

  function dueBadgeClass(item: LoanLedgerItem): string {
    if (item.urgency === "overdue") {
      return "border border-error-500/40 preset-tonal-error text-error-950-50";
    }
    if (item.urgency === "due_soon") {
      return "border border-warning-500/40 preset-tonal-warning text-warning-950-50";
    }
    return "border border-surface-300-700/60 preset-tonal-surface text-surface-700-300";
  }

  async function mutateLoan(
    item: LoanLedgerItem,
    action: "return" | "checkout",
  ) {
    if (pendingLoanIds.has(item.id)) return;
    const endpoint = loanActionEndpoint(item, action);
    if (!endpoint) return;

    const nextPending = new Set(pendingLoanIds);
    nextPending.add(item.id);
    pendingLoanIds = nextPending;
    actionError = "";
    actionAnnouncement = "";
    if (item.id in rowErrors) {
      const nextRowErrors = { ...rowErrors };
      delete nextRowErrors[item.id];
      rowErrors = nextRowErrors;
    }

    try {
      const res = await fetch(endpoint, {
        method: "POST",
        headers: {
          ...profileHeaders,
        },
      });
      const payload = (await res.json().catch(() => ({}))) as {
        active_loan?: BookLoan | null;
        message?: string;
        detail?: string;
      };
      if (!res.ok) {
        const fallback =
          action === "checkout"
            ? "Library hold could not be checked out."
            : "Book loan could not be marked returned.";
        throw new Error(payload.message || payload.detail || fallback);
      }

      const nextActiveLoan =
        action === "checkout" ? normalizeBookLoan(payload.active_loan) : null;
      onLoanMutated?.({
        item,
        action,
        candidateId: item.candidate_id,
        readId: item.read_id,
        activeLoan: nextActiveLoan,
      });
      actionAnnouncement =
        action === "checkout"
          ? `Checked out hold for ${item.book_title}.`
          : `Marked ${item.book_title} as returned.`;
      const rowIndex = items.findIndex((entry) => entry.id === item.id);
      pendingMutationFocus = {
        itemId: item.id,
        action,
        rowIndex: rowIndex >= 0 ? rowIndex : 0,
        hadFocus: hasDialogFocus(),
      };
      refreshSeq += 1;
    } catch (err) {
      const fallback =
        action === "checkout"
          ? "Library hold could not be checked out."
          : "Book loan could not be marked returned.";
      const message = err instanceof Error ? err.message : fallback;
      rowErrors = { ...rowErrors, [item.id]: message };
      actionError = message;
    } finally {
      const remaining = new Set(pendingLoanIds);
      remaining.delete(item.id);
      pendingLoanIds = remaining;
    }
  }

  $effect(() => {
    if (!open) {
      loading = false;
      errorMessage = "";
      actionAnnouncement = "";
      actionError = "";
      rowErrors = {};
      pendingMutationFocus = null;
      pendingRetryFocus = null;
      return;
    }
    const path = buildLoansQueryPath();
    const headers = profileHeaders;
    const currentRefresh = refreshSeq;
    void currentRefresh;
    const seq = ++fetchSeq;
    const mutationFocus = pendingMutationFocus;
    pendingMutationFocus = null;
    const retryFocus = pendingRetryFocus;
    pendingRetryFocus = null;
    const controller = new AbortController();
    loading = true;
    errorMessage = "";

    if (retryFocus) {
      void tick().then(() => {
        if (!open || seq !== fetchSeq || !loading) return;
        parkRetryFocusTarget(
          retryFocus,
          [closeButton, '[data-ledger-status="active"]'],
          getDialogElement(),
        );
      });
    }

    void (async () => {
      try {
        const res = await fetch(path, {
          headers: { ...headers },
          signal: controller.signal,
        });
        if (seq !== fetchSeq) return;
        const payload = (await res.json().catch(() => ({}))) as {
          message?: string;
          detail?: string;
        };
        if (!res.ok) {
          throw new Error(
            payload.message ||
              payload.detail ||
              "Lending ledger could not be loaded.",
          );
        }
        const normalized = normalizeLoanLedgerResponse(payload);
        response = normalized;
        onSummaryLoaded?.(normalized.summary);
        loading = false;
        if (mutationFocus) {
          await restoreFocusAfterMutation(mutationFocus, seq);
        } else if (retryFocus) {
          await reconcileRetryFocus(retryFocus, "ready", seq);
        }
      } catch (err) {
        if (controller.signal.aborted || seq !== fetchSeq) return;
        loading = false;
        errorMessage =
          err instanceof Error
            ? err.message
            : "Lending ledger could not be loaded.";
        if (retryFocus) {
          await reconcileRetryFocus(retryFocus, "error", seq);
        } else if (mutationFocus) {
          await restoreFocusAfterMutationError(mutationFocus, seq);
        }
      }
    })();

    return () => {
      controller.abort();
    };
  });
</script>

<ModalDialog
  {open}
  ariaLabelledby={titleId}
  {opener}
  {onClose}
  class="my-auto w-[min(52rem,calc(100vw-2rem))] max-h-[min(44rem,calc(100dvh-3rem))] overflow-hidden rounded-xl border border-surface-300-700/70 preset-filled-surface-50-950 p-0 text-left shadow-2xl"
>
  <div
    bind:this={modalContentEl}
    data-lending-ledger-modal
    class="flex max-h-[min(44rem,calc(100dvh-3rem))] flex-col"
  >
    <!-- Header -->
    <div
      class="shrink-0 border-b border-surface-300-700/50 px-5 pt-5 pb-4 sm:px-6"
    >
      <div class="flex items-start justify-between gap-4">
        <div class="min-w-0">
          <h2
            id={titleId}
            class="font-serif text-2xl font-medium tracking-tight text-surface-950-50"
          >
            Lending Ledger
          </h2>
          <p class="mt-0.5 text-xs text-surface-600-400">
            Active loans, library holds, and return history
          </p>
        </div>
        <button
          bind:this={closeButton}
          type="button"
          class="focus-ring-inset flex size-9 shrink-0 items-center justify-center rounded-lg text-surface-600-400 transition-colors hover:bg-surface-200-800 hover:text-surface-950-50"
          aria-label="Close Lending Ledger"
          onclick={onClose}
        >
          <X size={18} aria-hidden="true" />
        </button>
      </div>

      <!-- Compact inline summary bar -->
      <div
        data-ledger-summary
        class="mt-3.5 flex flex-wrap items-center gap-2 text-xs font-medium tabular-nums"
      >
        <span
          data-ledger-summary-overdue
          class={`inline-flex items-center rounded-full px-2.5 py-0.5 ${
            summary.overdue > 0
              ? "preset-tonal-error text-error-950-50"
              : "preset-tonal-surface text-surface-600-400"
          }`}
        >
          {summary.overdue} Overdue
        </span>
        <span
          data-ledger-summary-due-soon
          class={`inline-flex items-center rounded-full px-2.5 py-0.5 ${
            summary.due_soon > 0
              ? "preset-tonal-warning text-warning-950-50"
              : "preset-tonal-surface text-surface-600-400"
          }`}
        >
          {summary.due_soon} Due soon
        </span>
        <span
          data-ledger-summary-active
          class="inline-flex items-center rounded-full preset-tonal-surface px-2.5 py-0.5 text-surface-900-100"
        >
          {summary.active_total} Active
        </span>
        <span
          data-ledger-summary-returned
          class="ml-1 text-surface-600-400"
        >
          {summary.returned} Returned
        </span>
      </div>
    </div>

    <!-- Filter bar -->
    <div
      class="flex shrink-0 flex-wrap items-center justify-between gap-3 border-b border-surface-300-700/50 bg-surface-100-900/70 px-5 py-3 sm:px-6"
    >
      <div
        role="group"
        aria-label="Loan status"
        class="inline-flex items-center rounded-lg border border-surface-300-700/70 bg-surface-200-800/70 p-0.5"
      >
        {#each STATUS_OPTIONS as option (option.value)}
          <button
            type="button"
            data-ledger-status={option.value}
            aria-pressed={statusFilter === option.value}
            class={`focus-ring-inset min-h-8 rounded-md px-3 py-1 text-xs font-medium transition-colors ${
              statusFilter === option.value
                ? "preset-filled-surface-50-950 text-surface-950-50 shadow-sm"
                : "text-surface-600-400 hover:text-surface-950-50"
            }`}
            onclick={() => setStatus(option.value)}
          >
            {option.label}
          </button>
        {/each}
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <select
          aria-label="Filter by direction"
          data-ledger-direction-select
          bind:value={directionFilter}
          class="select focus-ring-inset min-h-9 w-auto rounded-lg border border-surface-300-700/70 bg-surface-50-950 py-1 pr-8 pl-3 text-xs font-medium text-surface-950-50"
        >
          {#each DIRECTION_OPTIONS as option (option.value)}
            <option value={option.value}>{option.label}</option>
          {/each}
        </select>

        <select
          aria-label="Filter by borrower"
          data-ledger-counterparty-select
          bind:value={counterpartyFilter}
          class="select focus-ring-inset min-h-9 w-auto max-w-[14rem] rounded-lg border border-surface-300-700/70 bg-surface-50-950 py-1 pr-8 pl-3 text-xs font-medium text-surface-950-50"
        >
          <option value="">All borrowers ({counterparties.length})</option>
          {#each counterparties as cp (cp.counterparty)}
            <option value={cp.counterparty}>
              {cp.active_count > 0
                ? `${cp.counterparty} (${cp.active_count})`
                : `${cp.counterparty} (${cp.total_count} past)`}
            </option>
          {/each}
        </select>

        <button
          type="button"
          data-ledger-overdue-toggle
          aria-pressed={overdueOnly}
          class={`focus-ring-inset min-h-9 rounded-lg border px-3 py-1 text-xs font-medium transition-colors ${
            overdueOnly
              ? "border-error-500/60 preset-tonal-error text-error-950-50"
              : "border-surface-300-700/70 bg-surface-50-950 text-surface-700-300 hover:bg-surface-200-800 hover:text-surface-950-50"
          }`}
          onclick={toggleOverdueOnly}
        >
          Overdue only
        </button>
      </div>
    </div>

    <StatusRegion
      role={actionError || errorMessage ? "alert" : "status"}
      message={statusAnnouncement}
    />

    <!-- Scrollable list -->
    <div
      class="min-h-0 flex-1 overflow-y-auto divide-y divide-surface-300-700/50"
    >
      {#if errorMessage}
        <div
          class="flex flex-col items-center justify-center gap-3 px-6 py-10 text-center"
        >
          <p role="alert" class="text-sm text-error-600-400">
            {errorMessage}
          </p>
          <button
            type="button"
            data-ledger-retry
            class="btn btn-sm focus-ring-inset min-h-9 preset-tonal-surface"
            onclick={retryLoad}
          >
            <RefreshCw size={14} aria-hidden="true" />
            <span>Retry</span>
          </button>
        </div>
      {:else if loading && items.length === 0}
        <div
          class="flex items-center justify-center gap-2 px-6 py-10 text-sm text-surface-600-400"
        >
          <LoaderCircle size={16} class="animate-spin" aria-hidden="true" />
          <span>Loading lending ledger…</span>
        </div>
      {:else if items.length === 0}
        <div
          class="flex flex-col items-center justify-center gap-3 px-6 py-10 text-center"
        >
          <p class="text-sm text-surface-600-400">
            {#if hasActiveFilters}
              No loans match the current filters.
            {:else}
              No active loans or library holds right now.
            {/if}
          </p>
          {#if hasActiveFilters}
            <button
              type="button"
              data-ledger-reset-filters
              class="btn btn-sm focus-ring-inset min-h-9 preset-tonal-surface"
              onclick={resetFilters}
            >
              Reset filters
            </button>
          {/if}
        </div>
      {:else}
        {#each items as item (item.id)}
          {const dueText = $derived(item.is_active ? formatLoanDueText(item) : "")}
          {const badgeText = $derived(formatLoanBadgeText(item))}
          {const isMutating = $derived(pendingLoanIds.has(item.id))}
          {const rowError = $derived(rowErrors[item.id] ?? "")}
          <div
            data-lending-ledger-row={item.id}
            class="flex flex-wrap items-center justify-between gap-3 px-5 py-4 transition-colors hover:bg-surface-100-900/50 sm:flex-nowrap sm:px-6"
          >
            <div class="min-w-0 flex-1 space-y-1.5">
              <div class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                {#if item.book_scope !== "orphaned"}
                  <button
                    type="button"
                    data-ledger-book-title={item.id}
                    class="focus-ring-inset rounded text-left text-sm font-semibold text-surface-950-50 transition-colors hover:text-primary-600-400 hover:underline sm:text-base"
                    onclick={() => onSelectBook(item)}
                  >
                    {item.book_title}
                  </button>
                {:else}
                  <span
                    data-ledger-orphaned-title={item.id}
                    class="text-sm font-semibold text-surface-600-400 sm:text-base"
                  >
                    {item.book_title}
                  </span>
                {/if}
                {#if item.book_author}
                  <span class="text-xs text-surface-600-400">
                    by {item.book_author}
                  </span>
                {/if}
              </div>

              <div class="flex flex-wrap items-center gap-2 text-xs">
                {#if item.is_active}
                  {#if dueText}
                    <span
                      class={`inline-flex items-center rounded-full px-2.5 py-0.5 font-medium tabular-nums ${dueBadgeClass(item)}`}
                    >
                      {dueText}
                    </span>
                  {/if}
                  <span
                    class={`inline-flex items-center rounded-full px-2.5 py-0.5 font-medium ${
                      item.direction === "hold"
                        ? "preset-tonal-primary text-primary-950-50"
                        : "preset-tonal-surface text-surface-800-200"
                    }`}
                  >
                    {badgeText}
                  </span>
                  {#if item.direction !== "hold"}
                    <span class="tabular-nums text-surface-600-400">
                      Loaned {item.loaned_at}
                    </span>
                  {:else if !dueText}
                    <span class="tabular-nums text-surface-600-400">
                      Placed {item.loaned_at}
                    </span>
                  {/if}
                {:else}
                  <span
                    class="inline-flex items-center rounded-full preset-tonal-surface px-2.5 py-0.5 font-medium tabular-nums text-surface-800-200"
                  >
                    Returned {item.returned_at}
                  </span>
                  <span
                    class="inline-flex items-center rounded-full border border-surface-300-700/60 px-2.5 py-0.5 font-medium text-surface-700-300"
                  >
                    {badgeText}
                  </span>
                  <span class="tabular-nums text-surface-600-400">
                    Loaned {item.loaned_at}
                  </span>
                {/if}
                {#if item.note}
                  <span class="text-surface-600-400">· {item.note}</span>
                {/if}
              </div>

              {#if rowError}
                <p role="alert" class="text-xs text-error-600-400">
                  {rowError}
                </p>
              {/if}
            </div>

            <div class="flex shrink-0 items-center gap-2">
              {#if item.book_scope !== "orphaned"}
                <button
                  type="button"
                  data-ledger-open={item.id}
                  class="btn btn-sm focus-ring-inset min-h-9 text-xs text-surface-700-300 hover:bg-surface-200-800 hover:text-surface-950-50"
                  aria-label={`Open ${item.book_title}`}
                  onclick={() => onSelectBook(item)}
                >
                  Open
                </button>
              {/if}
              {#if canMutateLoan(item)}
                {#if item.direction === "hold"}
                  <button
                    type="button"
                    data-ledger-checkout={item.id}
                    data-pending-trigger
                    aria-disabled={isMutating}
                    aria-busy={isMutating}
                    class="btn btn-sm focus-ring-inset min-h-9 border border-surface-300-700 preset-tonal-surface text-xs font-medium text-surface-950-50"
                    onclick={() => void mutateLoan(item, "checkout")}
                  >
                    {isMutating ? "Checking out…" : "Check out hold"}
                  </button>
                {:else}
                  <button
                    type="button"
                    data-ledger-return={item.id}
                    data-pending-trigger
                    aria-disabled={isMutating}
                    aria-busy={isMutating}
                    class="btn btn-sm focus-ring-inset min-h-9 preset-filled-primary-500 text-xs font-medium"
                    onclick={() => void mutateLoan(item, "return")}
                  >
                    {isMutating ? "Returning…" : "Mark returned"}
                  </button>
                {/if}
              {/if}
            </div>
          </div>
        {/each}
      {/if}
    </div>
  </div>
</ModalDialog>
