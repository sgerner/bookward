<script lang="ts">
  import { enhance, type SubmitFunction } from "$app/forms";
  import { tick, untrack } from "svelte";
  import { BookOpen, Check, ChevronDown, RefreshCw, X } from "@lucide/svelte";
  import type { FocusTarget } from "#lib/actions/modal-focus.js";
  import FormField from "#lib/components/FormField.svelte";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import MarkReadErrorAlert from "#lib/components/MarkReadErrorAlert.svelte";
  import ProfileField from "#lib/components/ProfileField.svelte";
  import StarRating from "#lib/components/StarRating.svelte";
  import type { ScoreMutationFence } from "#lib/job-tracker.js";
  import { createMarkReadSubmit } from "#lib/mark-read-form-action.js";
  import {
    FUTURE_READ_DATE_MESSAGE,
    READ_DATE_INPUT_VALIDATION_MESSAGE,
    READ_DATE_UPDATE_VALIDATION_MESSAGE,
  } from "#lib/reading-history-dates.js";
  import { MAX_READ_REVIEW_LENGTH } from "#lib/reading-history-reviews.js";
  import {
    REVIEW_DIMENSION_OPTIONS,
    countReviewDimensions,
    hasReviewDimensions,
    normalizeReviewDimensions,
    type ReviewDimensionKey,
    type ReviewDimensions,
  } from "#lib/review-dimensions.js";
  import ToggleButtonGroup from "#lib/components/ToggleButtonGroup.svelte";
  import type {
    ActionResponseData,
    OptimisticChange,
    PageBook,
  } from "./types.js";

  let {
    book,
    initialHistorical = false,
    error = $bindable(""),
    fieldErrors = $bindable<Record<string, string>>({}),
    opener = undefined,
    resolveMarkReadFallback = undefined,
    profileId = undefined,
    view = undefined,
    runId = undefined,
    onRefreshToday,
    isPending,
    submitMarkRead: submitMarkReadOverride = undefined,
    getEpoch = undefined,
    isModalOpen = undefined,
    setPending = undefined,
    beginScoreMutation = undefined,
    startOptimistic = undefined,
    announceActionError = undefined,
    onMarkReadSuccess = undefined,
    flushTelemetry = undefined,
    motionDuration,
    onClose,
  }: {
    book: PageBook | null;
    initialHistorical?: boolean;
    error?: string;
    fieldErrors?: Record<string, string>;
    opener?: Element | null;
    resolveMarkReadFallback?: FocusTarget | readonly FocusTarget[];
    profileId?: string;
    view?: string;
    runId?: string;
    onRefreshToday?: () => string;
    isPending: (key: string) => boolean;
    submitMarkRead?: (bookId: number) => SubmitFunction;
    getEpoch?: () => number;
    isModalOpen?: () => boolean;
    setPending?: (key: string, pending: boolean) => void;
    beginScoreMutation?: (actionKey: string) => ScoreMutationFence;
    startOptimistic?: (formData: FormData) => OptimisticChange | void;
    announceActionError?: (message: string) => void;
    onMarkReadSuccess?: (params: {
      bookId: number;
      bookSnapshot: PageBook | null;
      responseData?: ActionResponseData;
      trackedSeq?: number;
    }) => void;
    flushTelemetry?: () => Promise<void> | void;
    motionDuration: (duration: number) => number;
    onClose: () => void;
  } = $props();

  function submitMarkRead(bookId: number): SubmitFunction {
    if (submitMarkReadOverride) {
      return submitMarkReadOverride(bookId);
    }
    const expectedEpoch = getEpoch?.();
    const bookSnapshot = book?.id === bookId ? { ...book } : null;
    const actionKey = `shortlist-read-${bookId}`;
    let scoreMutationFence: ScoreMutationFence | null = null;
    return createMarkReadSubmit<ActionResponseData>({
      bookId,
      isPending,
      getView: () => view ?? "",
      setError: (message) => {
        if (expectedEpoch !== undefined && getEpoch && getEpoch() !== expectedEpoch) {
          return;
        }
        const openNow = isModalOpen ? isModalOpen() : book !== null;
        if (!openNow && message) {
          announceActionError?.(message);
          return;
        }
        error = message;
      },
      setFieldErrors: (nextFieldErrors) => {
        if (expectedEpoch !== undefined && getEpoch && getEpoch() !== expectedEpoch) {
          return;
        }
        fieldErrors = nextFieldErrors;
      },
      setPending: (key, nextPending) => {
        if (nextPending) {
          scoreMutationFence?.finish();
          scoreMutationFence = beginScoreMutation?.(actionKey) ?? null;
        } else {
          scoreMutationFence?.finish();
          scoreMutationFence = null;
        }
        setPending?.(key, nextPending);
      },
      startOptimistic: (formData) => startOptimistic?.(formData),
      closeModal: onClose,
      onSuccess: (responseData) => {
        if (expectedEpoch !== undefined && getEpoch && getEpoch() !== expectedEpoch) {
          return;
        }
        onMarkReadSuccess?.({
          bookId,
          bookSnapshot,
          responseData,
          trackedSeq: scoreMutationFence?.seq,
        });
      },
      flushTelemetry,
    });
  }

  let markReadRating = $state<number | null>(0);
  let markReadHistorical = $state(untrack(() => Boolean(initialHistorical)));
  let markReadDate = $state("");
  let markReadReview = $state("");
  let markReadReviewDimensions = $state<ReviewDimensions>({});
  let reviewRubricOpen = $state(false);
  let markReadDateInput = $state<HTMLInputElement | null>(null);
  let modalBody = $state<HTMLDivElement | null>(null);
  let previousBookId: number | null = untrack(() => book?.id ?? null);
  const hasDateError = $derived(
    Boolean(
      fieldErrors.read_at ||
        (error &&
          (error === READ_DATE_INPUT_VALIDATION_MESSAGE ||
            error === FUTURE_READ_DATE_MESSAGE ||
            error === READ_DATE_UPDATE_VALIDATION_MESSAGE ||
            /completion date/i.test(error))),
    ),
  );
  const readAtError = $derived(
    fieldErrors.read_at ?? (hasDateError ? error : ""),
  );
  const reviewError = $derived(fieldErrors.review ?? "");
  const reviewDimensionsError = $derived(fieldErrors.review_dimensions ?? "");
  const scoredDimensionCount = $derived(
    countReviewDimensions(markReadReviewDimensions),
  );
  const serializedReviewDimensions = $derived(
    hasReviewDimensions(markReadReviewDimensions)
      ? JSON.stringify(normalizeReviewDimensions(markReadReviewDimensions))
      : "",
  );

  function setMarkReadDimension(
    key: ReviewDimensionKey,
    nextScore: number | null,
  ) {
    if (pending) return;
    const next: ReviewDimensions = { ...markReadReviewDimensions };
    if (nextScore === null) {
      delete next[key];
    } else {
      next[key] = nextScore;
    }
    markReadReviewDimensions = normalizeReviewDimensions(next);
    if (fieldErrors.review_dimensions) {
      const nextErrors = { ...fieldErrors };
      delete nextErrors.review_dimensions;
      fieldErrors = nextErrors;
    }
  }

  function clearMarkReadDate() {
    if (pending) return;
    markReadDate = "";
    if (hasDateError) {
      error = "";
    }
    if (fieldErrors.read_at) {
      const nextErrors = { ...fieldErrors };
      delete nextErrors.read_at;
      fieldErrors = nextErrors;
    }
    markReadDateInput?.focus();
  }

  const pending = $derived(book ? isPending(`shortlist-read-${book.id}`) : false);
  const effectiveRunId = $derived(
    (runId !== undefined ? runId : (book?.recommendation_run_id ?? "")).trim(),
  );

  function handleClose() {
    if (!pending) {
      onClose();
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
      markReadReview = "";
      markReadReviewDimensions = {};
      reviewRubricOpen = false;
      fieldErrors = {};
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
        aria-disabled={pending}
        onclick={handleClose}
      ><X size={17} /></button>
    </div>

    <form
      method="POST"
      action="?/markRead"
      aria-describedby={!readAtError && !reviewError && error ? "mark-read-error" : undefined}
      use:enhance={submitMarkRead(book.id)}
      class="min-w-0 [@media(min-height:28rem)]:flex [@media(min-height:28rem)]:min-h-0 [@media(min-height:28rem)]:flex-1 [@media(min-height:28rem)]:flex-col"
    >
      <div
        bind:this={modalBody}
        class="min-w-0 p-4 sm:px-6 sm:py-5 [@media(min-height:28rem)]:min-h-0 [@media(min-height:28rem)]:flex-1 [@media(min-height:28rem)]:overflow-y-auto"
      >
        <ProfileField {profileId} {view} />
        <input type="hidden" name="id" value={book.id} />
        {#if effectiveRunId}<input type="hidden" name="run_id" value={effectiveRunId} />{/if}
        <input type="hidden" name="rating" value={markReadRating || ""} />
        <input type="hidden" name="historical" value={markReadHistorical ? "1" : ""} />
        <input
          type="hidden"
          name="review_dimensions"
          value={serializedReviewDimensions}
        />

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

        <div class="mt-5">
          <p id="mark-read-timing-heading" class="text-sm font-semibold text-surface-950-50">When did you read this book?</p>
          <ToggleButtonGroup
            labelledBy="mark-read-timing-heading"
            columns={2}
            class="mt-2 grid grid-cols-1 gap-2 sm:grid-cols-2"
            ariaDisabled={pending}
            options={[
              { value: false, label: "Finished recently" },
              { value: true, label: "Read in the past" },
            ]}
            bind:value={markReadHistorical}
          />
        </div>

        <FormField
          id="mark-read-date"
          label="Completion date"
          labelMeta="Optional"
          class="mt-4 grid gap-2"
          labelClass="text-sm font-semibold text-surface-950-50"
          hint="Enter YYYY, YYYY-MM, or YYYY-MM-DD. Future dates are not allowed."
          hintClass="text-xs text-surface-600-400"
          error={readAtError}
          errorRole="alert"
        >
          {#snippet children(field)}
            <div class="flex flex-wrap items-center gap-2">
              <input
                {...field}
                bind:this={markReadDateInput}
                type="text"
                name="read_at"
                autocomplete="off"
                placeholder="YYYY, YYYY-MM, or YYYY-MM-DD"
                readonly={pending}
                aria-busy={pending || undefined}
                onfocus={() => onRefreshToday?.()}
                oninput={() => {
                  if (!pending && hasDateError) error = "";
                  if (fieldErrors.read_at) {
                    const nextErrors = { ...fieldErrors };
                    delete nextErrors.read_at;
                    fieldErrors = nextErrors;
                  }
                }}
                bind:value={markReadDate}
                class="input min-h-10 w-full text-sm preset-tonal-surface sm:w-72"
              />
              {#if markReadDate}
                <button
                  type="button"
                  class="btn btn-sm btn-reflow min-h-10 preset-tonal-surface"
                  aria-disabled={pending}
                  onclick={clearMarkReadDate}
                >Clear date</button>
              {/if}
            </div>
          {/snippet}
        </FormField>

        <MarkReadErrorAlert
          id="mark-read-error"
          message={readAtError || reviewError || reviewDimensionsError ? "" : error}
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
            ariaDisabled={pending}
            busy={pending || undefined}
          />
        </div>

        <div class="mt-4 rounded-2xl border border-surface-200-800/80 bg-surface-950/5">
          <button
            type="button"
            data-mark-read-rubric-toggle
            aria-expanded={reviewRubricOpen}
            aria-controls="mark-read-review-dimensions-panel"
            aria-disabled={pending}
            onclick={() => {
              if (!pending) reviewRubricOpen = !reviewRubricOpen;
            }}
            class="flex min-h-11 w-full items-center justify-between gap-3 rounded-2xl px-3.5 py-2.5 text-left text-sm font-semibold text-surface-950-50 transition-colors hover:bg-surface-950/5 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary-500 motion-reduce:transition-none"
          >
            <span class="min-w-0 flex-1">Review breakdown</span>
            <span class="flex shrink-0 items-center gap-2 text-xs font-normal text-surface-600-400">
              <span>
                {scoredDimensionCount > 0
                  ? `${scoredDimensionCount} of 4 scored`
                  : "Optional"}
              </span>
              <ChevronDown
                size={16}
                aria-hidden="true"
                class={`transition-transform motion-reduce:transition-none ${reviewRubricOpen ? "rotate-180" : ""}`}
              />
            </span>
          </button>

          {#if reviewRubricOpen}
            <div
              id="mark-read-review-dimensions-panel"
              data-mark-read-rubric-panel
              class="grid gap-3 border-t border-surface-200-800/70 px-3.5 py-3"
            >
              <p class="text-xs leading-5 text-surface-600-400">
                Score any dimensions on the quarter-star scale. These are saved independently from your overall rating.
              </p>
              <div class="grid gap-2.5">
                {#each REVIEW_DIMENSION_OPTIONS as option (option.key)}
                  <div class="grid gap-1">
                    <span
                      id={`mark-read-dim-${option.key}-label`}
                      class="text-xs font-semibold text-surface-800-200"
                    >
                      {option.label}
                    </span>
                    <StarRating
                      size="sm"
                      value={markReadReviewDimensions[option.key] ?? null}
                      label={`${option.label} rating`}
                      labelledBy={`mark-read-dim-${option.key}-label`}
                      clearLabel={`Clear ${option.label.toLowerCase()} rating`}
                      groupKey={`mark-read-dim-${option.key}`}
                      ariaDisabled={pending}
                      busy={pending || undefined}
                      onchange={(nextScore) =>
                        setMarkReadDimension(option.key, nextScore)}
                    />
                  </div>
                {/each}
              </div>
              {#if reviewDimensionsError}
                <p
                  role="alert"
                  class="text-xs font-medium leading-5 text-error-600-400"
                >
                  {reviewDimensionsError}
                </p>
              {/if}
            </div>
          {/if}
        </div>

        <FormField
          id="mark-read-review"
          label="Personal review"
          labelMeta="Optional"
          class="mt-4 grid gap-2"
          labelClass="text-sm font-semibold text-surface-950-50"
          hint="Saved privately in your local reading history."
          hintClass="text-xs text-surface-600-400"
          error={reviewError}
          errorRole="alert"
        >
          {#snippet children(field)}
            <textarea
              {...field}
              name="review"
              rows="3"
              maxlength={MAX_READ_REVIEW_LENGTH}
              placeholder="Add your thoughts on this book…"
              readonly={pending}
              aria-busy={pending || undefined}
              oninput={() => {
                if (fieldErrors.review) {
                  const nextErrors = { ...fieldErrors };
                  delete nextErrors.review;
                  fieldErrors = nextErrors;
                }
              }}
              bind:value={markReadReview}
              class="textarea w-full resize-y rounded-xl px-3 py-2 text-sm leading-6 preset-tonal-surface"
            ></textarea>
          {/snippet}
        </FormField>
      </div>

      <div class="flex shrink-0 flex-col-reverse gap-2 border-t border-surface-200-800/70 bg-surface-950/5 p-4 sm:flex-row sm:justify-end sm:px-6 sm:py-3.5">
        <button
          type="button"
          class="btn btn-reflow min-h-11 preset-tonal-surface"
          aria-disabled={pending}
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
  #mark-read-date[aria-invalid="true"],
  #mark-read-review[aria-invalid="true"] {
    --tw-ring-color: var(--color-error-500);
    border-color: var(--color-error-500);
  }
</style>
