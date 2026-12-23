<script lang="ts">
  import { tick } from "svelte";
  import {
    formatLoanBadgeText,
    formatLoanDueText,
    getLoanUrgency,
    isLibraryHold,
    MAX_LOAN_COUNTERPARTY_LENGTH,
    MAX_LOAN_NOTE_LENGTH,
    parseBookLoanPayload,
    todayIsoDate,
    type BookHoldCheckoutInput,
    type BookLoan,
    type BookLoanInput,
    type HoldStatus,
    type LoanDirection,
  } from "#lib/book-loans.js";

  type Props = {
    itemId: number;
    scope: "shortlist" | "history";
    bookTitle: string;
    owned?: boolean;
    activeLoan?: BookLoan | null;
    pending?: boolean;
    error?: string;
    onSave: (input: BookLoanInput) => Promise<boolean>;
    onReturn: () => Promise<boolean>;
    onCheckoutHold?: (input?: BookHoldCheckoutInput) => Promise<boolean>;
  };

  let {
    itemId,
    scope,
    bookTitle,
    owned = false,
    activeLoan = null,
    pending = false,
    error = "",
    onSave,
    onReturn,
    onCheckoutHold,
  }: Props = $props();

  let editorOpen = $state(false);
  let direction = $state<LoanDirection>("borrowed");
  let counterparty = $state("");
  let loanedAt = $state("");
  let dueAt = $state("");
  let holdStatus = $state<HoldStatus>("waiting");
  let queuePosition = $state("");
  let estimatedWaitDays = $state("");
  let pickupExpiresAt = $state("");
  let note = $state("");
  let localError = $state("");

  const activeIsHold = $derived(isLibraryHold(activeLoan));
  const editingHold = $derived(direction === "hold");
  const urgency = $derived(activeLoan ? getLoanUrgency(activeLoan) : "normal");
  const dueText = $derived(activeLoan ? formatLoanDueText(activeLoan) : "");
  const badgeText = $derived(activeLoan ? formatLoanBadgeText(activeLoan) : "");
  const effectiveError = $derived(localError || error);

  const badgeToneClass = $derived(
    urgency === "overdue"
      ? "border-error-500/60 preset-tonal-error text-error-950-50"
      : urgency === "due_soon"
        ? "border-warning-500/60 preset-tonal-warning text-warning-950-50"
        : activeIsHold
          ? "border-primary-500/50 preset-tonal-primary text-primary-950-50"
          : "border-secondary-500/50 preset-tonal-secondary text-secondary-950-50",
  );

  function openEditor() {
    if (pending) return;
    localError = "";
    if (activeLoan) {
      direction = activeLoan.direction;
      counterparty = activeLoan.counterparty;
      loanedAt = activeLoan.loaned_at;
      dueAt = activeLoan.due_at ?? "";
      holdStatus = activeLoan.hold_status ?? "waiting";
      queuePosition =
        activeLoan.queue_position !== undefined &&
        activeLoan.queue_position !== null
          ? String(activeLoan.queue_position)
          : "";
      estimatedWaitDays =
        activeLoan.estimated_wait_days !== undefined &&
        activeLoan.estimated_wait_days !== null
          ? String(activeLoan.estimated_wait_days)
          : "";
      pickupExpiresAt = activeLoan.pickup_expires_at ?? "";
      note = activeLoan.note ?? "";
    } else {
      direction = owned ? "lent" : "borrowed";
      counterparty = "";
      loanedAt = todayIsoDate();
      dueAt = "";
      holdStatus = "waiting";
      queuePosition = "";
      estimatedWaitDays = "";
      pickupExpiresAt = "";
      note = "";
    }
    editorOpen = true;
  }

  async function restoreTriggerFocus() {
    await tick();
    if (document.activeElement && document.activeElement !== document.body) {
      return;
    }
    const key = `${scope}-${itemId}`;
    const target =
      document.querySelector<HTMLElement>(`[data-book-loan-edit="${key}"]`) ??
      document.querySelector<HTMLElement>(`[data-book-loan-open="${key}"]`);
    target?.focus();
  }

  async function closeEditor() {
    if (pending) return;
    localError = "";
    editorOpen = false;
    await restoreTriggerFocus();
  }

  function handleFormKeydown(event: KeyboardEvent) {
    if (
      event.key !== "Escape" ||
      event.isComposing ||
      event.defaultPrevented ||
      pending
    ) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    void closeEditor();
  }

  async function handleSubmit(event: SubmitEvent) {
    event.preventDefault();
    if (pending) return;
    localError = "";
    const parsed = parseBookLoanPayload(
      direction === "hold"
        ? {
            direction,
            counterparty,
            loaned_at: loanedAt,
            due_at: null,
            hold_status: holdStatus,
            queue_position: queuePosition || null,
            estimated_wait_days: estimatedWaitDays || null,
            pickup_expires_at: pickupExpiresAt || null,
            note,
          }
        : {
            direction,
            counterparty,
            loaned_at: loanedAt,
            due_at: dueAt || null,
            note,
          },
    );
    if (!parsed.ok) {
      localError = parsed.message;
      return;
    }
    const saved = await onSave(parsed.value);
    if (saved) {
      editorOpen = false;
      localError = "";
      await restoreTriggerFocus();
    }
  }

  async function handleReturn() {
    if (pending) return;
    localError = "";
    const ok = await onReturn();
    if (ok) {
      editorOpen = false;
      await restoreTriggerFocus();
    }
  }

  async function handleCheckoutHold() {
    if (pending || !onCheckoutHold) return;
    localError = "";
    const ok = await onCheckoutHold({ loaned_at: todayIsoDate() });
    if (ok) {
      editorOpen = false;
      await restoreTriggerFocus();
    }
  }
</script>

<div class="contents" data-book-loan-controls={`${scope}-${itemId}`}>
  {#if activeLoan}
    <span
      data-book-loan-badge={`${scope}-${itemId}`}
      data-loan-direction={activeLoan.direction}
      data-hold-status={activeIsHold ? (activeLoan.hold_status ?? "waiting") : undefined}
      data-loan-urgency={urgency}
      class={`inline-flex min-h-9 max-w-full flex-wrap items-center gap-x-1.5 gap-y-0.5 rounded-lg border px-2.5 py-1 text-xs font-medium ${badgeToneClass}`}
    >
      <span class="truncate max-w-52">{badgeText}</span>
      {#if dueText}
        <span class="text-[11px] font-semibold opacity-90">· {dueText}</span>
      {/if}
    </span>
    <button
      type="button"
      data-book-loan-edit={`${scope}-${itemId}`}
      aria-disabled={pending}
      aria-expanded={editorOpen}
      aria-label={activeIsHold
        ? `Edit library hold for ${bookTitle}`
        : `Edit loan for ${bookTitle}`}
      class="btn btn-xs btn-reflow min-h-9 border border-surface-400-600/40 preset-tonal-surface"
      onclick={() => (editorOpen ? void closeEditor() : openEditor())}
    >
      {editorOpen ? "Close" : activeIsHold ? "Edit hold" : "Edit loan"}
    </button>
    {#if activeIsHold && onCheckoutHold}
      <button
        type="button"
        data-book-loan-checkout={`${scope}-${itemId}`}
        aria-disabled={pending}
        aria-busy={pending}
        aria-label={`Check out library hold for ${bookTitle}`}
        class="btn btn-xs btn-reflow min-h-9 border border-primary-500/50 preset-tonal-primary"
        onclick={() => void handleCheckoutHold()}
      >
        Check out hold
      </button>
    {/if}
    <button
      type="button"
      data-book-loan-return={`${scope}-${itemId}`}
      aria-disabled={pending}
      aria-busy={pending}
      aria-label={activeIsHold
        ? `Cancel library hold for ${bookTitle}`
        : `Mark ${bookTitle} as returned`}
      class={`btn btn-xs btn-reflow min-h-9 border ${
        activeIsHold
          ? "border-surface-400-600/40 preset-tonal-surface"
          : "border-success-500/50 preset-tonal-success"
      }`}
      onclick={() => void handleReturn()}
    >
      {activeIsHold ? "Cancel hold" : "Mark returned"}
    </button>
  {:else}
    <button
      type="button"
      data-book-loan-open={`${scope}-${itemId}`}
      aria-disabled={pending}
      aria-expanded={editorOpen}
      aria-label={`Record lent copy, borrowed copy, or library hold for ${bookTitle}`}
      class={`btn btn-xs btn-reflow min-h-9 border ${
        editorOpen
          ? "border-primary-500/60 preset-tonal-primary"
          : "border-surface-400-600/40 preset-tonal-surface"
      }`}
      onclick={() => (editorOpen ? void closeEditor() : openEditor())}
    >
      {editorOpen ? "Cancel loan" : "Lend / Borrow / Hold"}
    </button>
  {/if}
</div>

{#if editorOpen}
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <form
    novalidate
    data-book-loan-form={`${scope}-${itemId}`}
    class="mt-2 grid w-full gap-2.5 rounded-xl border border-surface-300-700/50 bg-surface-100-900/60 p-3 text-xs"
    onkeydown={handleFormKeydown}
    onsubmit={(event) => void handleSubmit(event)}
  >
    <div class="flex flex-wrap items-center gap-2">
      <div class="min-w-28 flex-1">
        <label
          for={`loan-direction-${scope}-${itemId}`}
          class="mb-1 block text-[11px] font-semibold text-surface-700-300"
        >
          Type
        </label>
        <select
          id={`loan-direction-${scope}-${itemId}`}
          data-book-loan-direction={`${scope}-${itemId}`}
          value={direction}
          aria-disabled={pending}
          onchange={(event) => {
            if (pending) {
              event.currentTarget.value = direction;
              return;
            }
            direction = event.currentTarget.value as LoanDirection;
          }}
          class="select min-h-9 w-full rounded-lg px-2 py-1 text-xs preset-tonal-surface"
        >
          <option value="borrowed">Borrowed</option>
          <option value="lent">Lent out</option>
          <option value="hold">Library hold</option>
        </select>
      </div>
      <div class="min-w-40 flex-[2]">
        <label
          for={`loan-counterparty-${scope}-${itemId}`}
          class="mb-1 block text-[11px] font-semibold text-surface-700-300"
        >
          {editingHold
            ? "Library or app"
            : direction === "borrowed"
              ? "Borrowed from"
              : "Lent to"}
        </label>
        <input
          id={`loan-counterparty-${scope}-${itemId}`}
          data-book-loan-counterparty={`${scope}-${itemId}`}
          type="text"
          required
          maxlength={MAX_LOAN_COUNTERPARTY_LENGTH}
          placeholder={editingHold
            ? "Libby, Seattle Public Library, or Hoopla"
            : direction === "borrowed"
              ? "Library, Libby, or friend"
              : "Friend or family member"}
          bind:value={counterparty}
          readonly={pending}
          class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
        />
      </div>
    </div>
    <div class="flex flex-wrap items-center gap-2">
      <div class="min-w-32 flex-1">
        <label
          for={`loan-date-${scope}-${itemId}`}
          class="mb-1 block text-[11px] font-semibold text-surface-700-300"
        >
          {editingHold ? "Hold placed" : "Loan date"}
        </label>
        <input
          id={`loan-date-${scope}-${itemId}`}
          data-book-loan-date={`${scope}-${itemId}`}
          type="date"
          required
          bind:value={loanedAt}
          readonly={pending}
          class="input min-h-9 w-full rounded-lg px-2 py-1 text-xs"
        />
      </div>
      {#if editingHold}
        <div class="min-w-32 flex-1">
          <label
            for={`hold-status-${scope}-${itemId}`}
            class="mb-1 block text-[11px] font-semibold text-surface-700-300"
          >
            Hold status
          </label>
          <select
            id={`hold-status-${scope}-${itemId}`}
            data-book-hold-status={`${scope}-${itemId}`}
            value={holdStatus}
            aria-disabled={pending}
            onchange={(event) => {
              if (pending) {
                event.currentTarget.value = holdStatus;
                return;
              }
              holdStatus = event.currentTarget.value as HoldStatus;
            }}
            class="select min-h-9 w-full rounded-lg px-2 py-1 text-xs preset-tonal-surface"
          >
            <option value="waiting">Waiting</option>
            <option value="ready">Ready</option>
            <option value="suspended">Suspended</option>
          </select>
        </div>
      {:else}
        <div class="min-w-32 flex-1">
          <label
            for={`loan-due-${scope}-${itemId}`}
            class="mb-1 block text-[11px] font-semibold text-surface-700-300"
          >
            Due date (optional)
          </label>
          <input
            id={`loan-due-${scope}-${itemId}`}
            data-book-loan-due={`${scope}-${itemId}`}
            type="date"
            bind:value={dueAt}
            readonly={pending}
            class="input min-h-9 w-full rounded-lg px-2 py-1 text-xs"
          />
        </div>
      {/if}
    </div>
    {#if editingHold}
      <div class="flex flex-wrap items-center gap-2">
        <div class="min-w-28 flex-1">
          <label
            for={`hold-queue-${scope}-${itemId}`}
            class="mb-1 block text-[11px] font-semibold text-surface-700-300"
          >
            Queue position (optional)
          </label>
          <input
            id={`hold-queue-${scope}-${itemId}`}
            data-book-hold-queue={`${scope}-${itemId}`}
            type="number"
            min="1"
            step="1"
            inputmode="numeric"
            placeholder="e.g. 4"
            bind:value={queuePosition}
            readonly={pending}
            class="input min-h-9 w-full rounded-lg px-2 py-1 text-xs"
          />
        </div>
        <div class="min-w-28 flex-1">
          <label
            for={`hold-wait-${scope}-${itemId}`}
            class="mb-1 block text-[11px] font-semibold text-surface-700-300"
          >
            Est. wait days (optional)
          </label>
          <input
            id={`hold-wait-${scope}-${itemId}`}
            data-book-hold-wait={`${scope}-${itemId}`}
            type="number"
            min="0"
            step="1"
            inputmode="numeric"
            placeholder="e.g. 14"
            bind:value={estimatedWaitDays}
            readonly={pending}
            class="input min-h-9 w-full rounded-lg px-2 py-1 text-xs"
          />
        </div>
        <div class="min-w-32 flex-1">
          <label
            for={`hold-pickup-${scope}-${itemId}`}
            class="mb-1 block text-[11px] font-semibold text-surface-700-300"
          >
            Pickup deadline (optional)
          </label>
          <input
            id={`hold-pickup-${scope}-${itemId}`}
            data-book-hold-pickup={`${scope}-${itemId}`}
            type="date"
            bind:value={pickupExpiresAt}
            readonly={pending}
            class="input min-h-9 w-full rounded-lg px-2 py-1 text-xs"
          />
        </div>
      </div>
    {/if}
    <div>
      <label
        for={`loan-note-${scope}-${itemId}`}
        class="mb-1 block text-[11px] font-semibold text-surface-700-300"
      >
        Note (optional)
      </label>
      <input
        id={`loan-note-${scope}-${itemId}`}
        data-book-loan-note={`${scope}-${itemId}`}
        type="text"
        maxlength={MAX_LOAN_NOTE_LENGTH}
        placeholder={editingHold
          ? "Format, branch, or hold notes"
          : "Edition, checkout details, or reminder"}
        bind:value={note}
        readonly={pending}
        class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
      />
    </div>
    {#if effectiveError}
      <p
        role="alert"
        class="text-[11px] font-medium leading-4 text-error-600-400"
      >
        {effectiveError}
      </p>
    {/if}
    <div class="flex flex-wrap items-center justify-end gap-2">
      <button
        type="button"
        class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
        aria-disabled={pending}
        onclick={() => void closeEditor()}
      >
        Cancel
      </button>
      <button
        type="submit"
        data-book-loan-save={`${scope}-${itemId}`}
        aria-disabled={pending}
        aria-busy={pending}
        class="btn btn-xs btn-reflow min-h-9 preset-filled-primary-500"
      >
        {pending ? "Saving…" : editingHold ? "Save hold" : "Save loan"}
      </button>
    </div>
  </form>
{:else if error}
  <p
    role="alert"
    class="mt-1 w-full text-[11px] font-medium leading-4 text-error-600-400"
  >
    {error}
  </p>
{/if}
