<script lang="ts">
  import { enhance, type SubmitFunction } from "$app/forms";
  import { tick, untrack } from "svelte";
  import { BookOpen, Check, RefreshCw, X } from "@lucide/svelte";
  import type { FocusTarget } from "#lib/actions/modal-focus.js";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import MarkReadErrorAlert from "#lib/components/MarkReadErrorAlert.svelte";
  import ProfileField from "#lib/components/ProfileField.svelte";
  import StarRating from "#lib/components/StarRating.svelte";
  import {
    FUTURE_READ_DATE_MESSAGE,
    READ_DATE_INPUT_VALIDATION_MESSAGE,
  } from "#lib/reading-history-dates.js";
  import type { PageBook } from "./types.js";

  let {
    book,
    initialHistorical = false,
    error = $bindable(""),
    opener = undefined,
    resolveMarkReadFallback = undefined,
    profileId = undefined,
    view = undefined,
    onRefreshToday,
    isPending,
    submitMarkRead,
    motionDuration,
    onClose,
  }: {
    book: PageBook | null;
    initialHistorical?: boolean;
    error?: string;
    opener?: Element | null;
    resolveMarkReadFallback?: FocusTarget | readonly FocusTarget[];
    profileId?: string;
    view?: string;
    onRefreshToday?: () => string;
    isPending: (key: string) => boolean;
    submitMarkRead: (bookId: number) => SubmitFunction;
    motionDuration: (duration: number) => number;
    onClose: () => void;
  } = $props();

  let markReadRating = $state<number | null>(0);
  let markReadHistorical = $state(untrack(() => Boolean(initialHistorical)));
  let markReadDate = $state("");
  let modalBody = $state<HTMLDivElement | null>(null);
  let previousBookId: number | null = untrack(() => book?.id ?? null);

  const pending = $derived(book ? isPending(`shortlist-read-${book.id}`) : false);
  const hasDateError = $derived(
    Boolean(
      error &&
        (error === READ_DATE_INPUT_VALIDATION_MESSAGE ||
          error === FUTURE_READ_DATE_MESSAGE ||
          /completion date/i.test(error)),
    ),
  );

  function handleClose() {
    if (!pending) {
      onClose();
    }
  }

  function clearDateError() {
    if (hasDateError) {
      error = "";
    }
  }

  $effect(() => {
    const nextId = book?.id ?? null;
    const nextHistorical = Boolean(initialHistorical);
    if (nextId !== previousBookId) {
      previousBookId = nextId;
      markReadRating = 0;
      markReadHistorical = nextHistorical;
      markReadDate = "";
    }
  });

  $effect(() => {
    if (!error) return;
    void tick().then(() => {
      modalBody?.querySelector("#mark-read-error")?.scrollIntoView({ block: "nearest" });
    });
  });
</script>

{#if book}
  <ModalDialog
    open={Boolean(book)}
    closeOnBackdrop={!pending}
    {opener}
    fallback={resolveMarkReadFallback}
    ariaLabelledby="mark-read-title"
    ariaDescribedby="mark-read-description"
    onClose={handleClose}
    class="relative isolate max-h-[min(42rem,calc(100dvh-2rem))] w-[min(36rem,calc(100vw-2rem))] overflow-y-auto rounded-[2rem] border border-primary-500/25 preset-filled-surface-50-950 shadow-2xl shadow-surface-950/60 [@media(min-height:28rem)]:flex [@media(min-height:28rem)]:flex-col [@media(min-height:28rem)]:overflow-y-hidden"
  >
    <div class="pointer-events-none absolute inset-0 -z-10 overflow-hidden" aria-hidden="true">
      <div class="absolute -right-20 -top-28 size-72 rounded-full bg-primary-500/15 blur-3xl"></div>
      <div class="absolute -bottom-28 -left-20 size-72 rounded-full bg-secondary-500/10 blur-3xl"></div>
    </div>
    <div class="flex shrink-0 items-start justify-between gap-4 border-b border-surface-200-800/70 p-4 sm:gap-4 sm:px-6 sm:py-4">
      <div class="flex min-w-0 flex-1 flex-wrap items-center gap-3 sm:gap-3.5">
        <span class="grid size-12 shrink-0 place-items-center rounded-2xl border border-primary-500/25 bg-primary-500/10 text-primary-600-400 shadow-inner shadow-primary-500/10">
          <BookOpen size={22} />
        </span>
        <div class="min-w-0 flex-1 basis-[4.5rem]">
          <p class="text-[0.68rem] font-semibold uppercase tracking-[0.22em] text-primary-600-400">Keep the story</p>
          <h2 id="mark-read-title" class="text-reflow mt-1 text-xl font-semibold leading-snug tracking-tight text-surface-950-50 sm:text-2xl">Mark Read: {book.title}</h2>
        </div>
      </div>
      <button
        type="button"
        class="btn btn-icon btn-sm min-h-9 min-w-9 shrink-0 rounded-full preset-tonal-surface"
        aria-label="Close Mark Read dialog"
        data-modal-initial-focus
        disabled={pending}
        onclick={handleClose}
      ><X size={17} /></button>
    </div>

    <form
      method="POST"
      action="?/markRead"
      use:enhance={submitMarkRead(book.id)}
      class="min-w-0 [@media(min-height:28rem)]:flex [@media(min-height:28rem)]:min-h-0 [@media(min-height:28rem)]:flex-1 [@media(min-height:28rem)]:flex-col"
    >
      <div
        bind:this={modalBody}
        class="min-w-0 p-4 sm:px-6 sm:py-5 [@media(min-height:28rem)]:min-h-0 [@media(min-height:28rem)]:flex-1 [@media(min-height:28rem)]:overflow-y-auto"
      >
        <ProfileField {profileId} {view} />
        <input type="hidden" name="id" value={book.id} />
        <input type="hidden" name="rating" value={markReadRating || ""} />
        <input type="hidden" name="historical" value={markReadHistorical ? "1" : ""} />

        <div class="flex flex-wrap items-center gap-4 rounded-2xl border border-surface-200-800/80 bg-surface-950/5 p-3">
          <div class="relative grid h-18 w-12 aspect-[2/3] shrink-0 place-items-center overflow-hidden rounded-xl border border-surface-200-800/80 bg-surface-900/40">
            <BookOpen size={22} class="text-surface-600-400" aria-hidden="true" />
            {#if book.cover_url}
              <img
                src={book.cover_url}
                alt=""
                width="48"
                height="72"
                class="absolute inset-0 h-full w-full object-cover"
                onerror={(event) => ((event.currentTarget as HTMLImageElement).hidden = true)}
              />
            {/if}
          </div>
          <div class="min-w-0 flex-1 basis-[8rem]">
            <p class="text-reflow text-lg font-semibold leading-snug text-surface-950-50">{book.title}</p>
            <p class="text-reflow mt-1 text-sm text-surface-700-300">{book.author}</p>
          </div>
          <span class="ml-auto hidden size-9 shrink-0 place-items-center rounded-full bg-secondary-500/10 text-secondary-600-400 sm:grid" aria-hidden="true"><Check size={17} /></span>
        </div>

        <p id="mark-read-description" class="mt-4 text-sm leading-6 text-surface-700-300">
          {markReadHistorical
            ? "Log a book you read in the past so your taste profile learns from it without attributing it as a fresh Bookward recommendation conversion."
            : "Add this book to your read history. You can leave a rating now, or keep the moment unrated."}
        </p>

        <div class="mt-4">
          <p class="text-sm font-semibold text-surface-950-50">When did you read this book?</p>
          <div class="mt-2 grid grid-cols-2 gap-2" role="group" aria-label="When did you read this book?">
            <button
              type="button"
              class={`btn btn-sm btn-reflow min-h-10 ${!markReadHistorical ? "preset-filled-primary-500" : "preset-tonal-surface"}`}
              aria-pressed={!markReadHistorical}
              disabled={pending}
              onclick={() => {
                if (!pending) markReadHistorical = false;
              }}
            >Finished recently</button>
            <button
              type="button"
              class={`btn btn-sm btn-reflow min-h-10 ${markReadHistorical ? "preset-filled-primary-500" : "preset-tonal-surface"}`}
              aria-pressed={markReadHistorical}
              disabled={pending}
              onclick={() => {
                if (!pending) markReadHistorical = true;
              }}
            >Read in the past</button>
          </div>
        </div>

        <div class="mt-4">
          <div class="flex items-baseline justify-between gap-3">
            <label for="mark-read-date" class="text-sm font-semibold text-surface-950-50">Completion date</label>
            <span class="text-xs text-surface-600-400">Optional</span>
          </div>
          <div class="mt-2 flex flex-wrap items-center gap-2">
            <input
              id="mark-read-date"
              type="text"
              name="read_at"
              inputmode="numeric"
              autocomplete="off"
              placeholder="YYYY, YYYY-MM, or YYYY-MM-DD"
              aria-invalid={hasDateError ? "true" : undefined}
              aria-describedby={hasDateError
                ? "mark-read-error mark-read-date-hint"
                : "mark-read-date-hint"}
              readonly={pending}
              aria-busy={pending || undefined}
              onfocus={() => onRefreshToday?.()}
              oninput={() => {
                if (!pending) clearDateError();
              }}
              bind:value={markReadDate}
              class="input min-h-10 w-full sm:w-72 text-sm preset-tonal-surface"
            />
            {#if markReadDate}
              <button
                type="button"
                class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                disabled={pending}
                onclick={() => {
                  if (!pending) {
                    markReadDate = "";
                    clearDateError();
                  }
                }}
              >Clear date</button>
            {/if}
          </div>
          <p id="mark-read-date-hint" class="mt-1 text-xs text-surface-600-400">
            Enter a year, month, or exact day. Future dates are not allowed.
          </p>
        </div>

        <MarkReadErrorAlert
          id="mark-read-error"
          message={error}
          transitionDuration={motionDuration(180)}
        />

        <div class="mt-4">
          <div class="flex items-baseline justify-between gap-3">
            <p id="mark-read-rating-label" class="text-sm font-semibold text-surface-950-50">How did it stay with you?</p>
            <span class="text-xs text-surface-600-400">Optional</span>
          </div>
          <StarRating
            bind:value={markReadRating}
            labelledBy="mark-read-rating-label"
            disabled={pending}
            busy={pending || undefined}
          />
        </div>
      </div>

      <div class="flex shrink-0 flex-col-reverse gap-2 border-t border-surface-200-800/70 bg-surface-950/5 p-4 sm:flex-row sm:justify-end sm:px-6 sm:py-3.5">
        <button
          type="button"
          class="btn btn-reflow min-h-11 preset-tonal-surface"
          disabled={pending}
          onclick={handleClose}
        >Not yet</button>
        <button
          type="submit"
          class="btn btn-reflow min-h-11 preset-filled-primary-500"
          aria-disabled={pending}
          aria-busy={pending}
        >
          {#if pending}<RefreshCw size={16} class="animate-spin" /> Saving…{:else}<Check size={16} /> Mark Read{/if}
        </button>
      </div>
    </form>
  </ModalDialog>
{/if}

<style>
  #mark-read-date[aria-invalid="true"] {
    --tw-ring-color: var(--color-error-500);
    border-color: var(--color-error-500);
  }
</style>
