<script lang="ts">
  import {
    formatLoanBadgeText,
    formatLoanDueText,
    getLoanUrgency,
    MAX_LOAN_COUNTERPARTY_LENGTH,
    MAX_LOAN_NOTE_LENGTH,
    parseBookLoanPayload,
    todayIsoDate,
    type BookLoan,
    type BookLoanInput,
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
  }: Props = $props();

  let editorOpen = $state(false);
  let direction = $state<LoanDirection>("borrowed");
  let counterparty = $state("");
  let loanedAt = $state("");
  let dueAt = $state("");
  let note = $state("");
  let localError = $state("");

  const urgency = $derived(activeLoan ? getLoanUrgency(activeLoan) : "normal");
  const dueText = $derived(activeLoan ? formatLoanDueText(activeLoan) : "");
  const badgeText = $derived(activeLoan ? formatLoanBadgeText(activeLoan) : "");
  const effectiveError = $derived(localError || error);

  const badgeToneClass = $derived(
    urgency === "overdue"
      ? "border-error-500/60 preset-tonal-error text-error-950-50"
      : urgency === "due_soon"
        ? "border-warning-500/60 preset-tonal-warning text-warning-950-50"
        : "border-secondary-500/50 preset-tonal-secondary text-secondary-950-50",
  );

  function openEditor() {
    localError = "";
    if (activeLoan) {
      direction = activeLoan.direction;
      counterparty = activeLoan.counterparty;
      loanedAt = activeLoan.loaned_at;
      dueAt = activeLoan.due_at ?? "";
      note = activeLoan.note ?? "";
    } else {
      direction = owned ? "lent" : "borrowed";
      counterparty = "";
      loanedAt = todayIsoDate();
      dueAt = "";
      note = "";
    }
    editorOpen = true;
  }

  function closeEditor() {
    localError = "";
    editorOpen = false;
  }

  async function handleSubmit(event: SubmitEvent) {
    event.preventDefault();
    if (pending) return;
    localError = "";
    const parsed = parseBookLoanPayload({
      direction,
      counterparty,
      loaned_at: loanedAt,
      due_at: dueAt || null,
      note,
    });
    if (!parsed.ok) {
      localError = parsed.message;
      return;
    }
    const saved = await onSave(parsed.value);
    if (saved) {
      editorOpen = false;
      localError = "";
    }
  }

  async function handleReturn() {
    if (pending) return;
    localError = "";
    const ok = await onReturn();
    if (ok) {
      editorOpen = false;
    }
  }
</script>

<div class="contents" data-book-loan-controls={`${scope}-${itemId}`}>
  {#if activeLoan}
    <span
      data-book-loan-badge={`${scope}-${itemId}`}
      data-loan-direction={activeLoan.direction}
      data-loan-urgency={urgency}
      class={`inline-flex min-h-9 max-w-full flex-wrap items-center gap-x-1.5 gap-y-0.5 rounded-lg border px-2.5 py-1 text-xs font-medium ${badgeToneClass}`}
    >
      <span class="truncate max-w-44">{badgeText}</span>
      {#if dueText}
        <span class="text-[11px] font-semibold opacity-90">· {dueText}</span>
      {/if}
    </span>
    <button
      type="button"
      data-book-loan-edit={`${scope}-${itemId}`}
      disabled={pending}
      aria-expanded={editorOpen}
      aria-label={`Edit loan for ${bookTitle}`}
      class="btn btn-xs btn-reflow min-h-9 border border-surface-400-600/40 preset-tonal-surface"
      onclick={() => (editorOpen ? closeEditor() : openEditor())}
    >
      {editorOpen ? "Close" : "Edit loan"}
    </button>
    <button
      type="button"
      data-book-loan-return={`${scope}-${itemId}`}
      disabled={pending}
      aria-busy={pending}
      aria-label={`Mark ${bookTitle} as returned`}
      class="btn btn-xs btn-reflow min-h-9 border border-success-500/50 preset-tonal-success"
      onclick={() => void handleReturn()}
    >
      Mark returned
    </button>
  {:else}
    <button
      type="button"
      data-book-loan-open={`${scope}-${itemId}`}
      disabled={pending}
      aria-expanded={editorOpen}
      aria-label={`Record lent or borrowed copy for ${bookTitle}`}
      class={`btn btn-xs btn-reflow min-h-9 border ${
        editorOpen
          ? "border-primary-500/60 preset-tonal-primary"
          : "border-surface-400-600/40 preset-tonal-surface"
      }`}
      onclick={() => (editorOpen ? closeEditor() : openEditor())}
    >
      {editorOpen ? "Cancel loan" : "Lend / Borrow"}
    </button>
  {/if}
</div>

{#if editorOpen}
  <form
    novalidate
    data-book-loan-form={`${scope}-${itemId}`}
    class="mt-2 grid w-full gap-2.5 rounded-xl border border-surface-300-700/50 bg-surface-100-900/60 p-3 text-xs"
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
          bind:value={direction}
          disabled={pending}
          class="select min-h-9 w-full rounded-lg px-2 py-1 text-xs preset-tonal-surface"
        >
          <option value="borrowed">Borrowed</option>
          <option value="lent">Lent out</option>
        </select>
      </div>
      <div class="min-w-40 flex-[2]">
        <label
          for={`loan-counterparty-${scope}-${itemId}`}
          class="mb-1 block text-[11px] font-semibold text-surface-700-300"
        >
          {direction === "borrowed" ? "Borrowed from" : "Lent to"}
        </label>
        <input
          id={`loan-counterparty-${scope}-${itemId}`}
          data-book-loan-counterparty={`${scope}-${itemId}`}
          type="text"
          required
          maxlength={MAX_LOAN_COUNTERPARTY_LENGTH}
          placeholder={direction === "borrowed"
            ? "Library, Libby, or friend"
            : "Friend or family member"}
          bind:value={counterparty}
          disabled={pending}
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
          Loan date
        </label>
        <input
          id={`loan-date-${scope}-${itemId}`}
          data-book-loan-date={`${scope}-${itemId}`}
          type="date"
          required
          bind:value={loanedAt}
          disabled={pending}
          class="input min-h-9 w-full rounded-lg px-2 py-1 text-xs"
        />
      </div>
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
          disabled={pending}
          class="input min-h-9 w-full rounded-lg px-2 py-1 text-xs"
        />
      </div>
    </div>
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
        placeholder="Edition, checkout details, or reminder"
        bind:value={note}
        disabled={pending}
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
        disabled={pending}
        onclick={closeEditor}
      >
        Cancel
      </button>
      <button
        type="submit"
        data-book-loan-save={`${scope}-${itemId}`}
        disabled={pending}
        aria-busy={pending}
        class="btn btn-xs btn-reflow min-h-9 preset-filled-primary-500"
      >
        {pending ? "Saving…" : "Save loan"}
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
