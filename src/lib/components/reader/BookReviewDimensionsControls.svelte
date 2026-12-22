<script lang="ts">
  import StarRating from "#lib/components/StarRating.svelte";
  import {
    REVIEW_DIMENSION_OPTIONS,
    formatReviewDimensionScore,
    hasReviewDimensions,
    normalizeReviewDimensions,
    type ReviewDimensionKey,
    type ReviewDimensions,
  } from "#lib/review-dimensions.js";

  type Props = {
    itemId: number;
    bookTitle: string;
    reviewDimensions?: ReviewDimensions | null;
    pending?: boolean;
    error?: string;
    onSave: (input: { review_dimensions: ReviewDimensions }) => Promise<boolean>;
  };

  let {
    itemId,
    bookTitle,
    reviewDimensions = {},
    pending = false,
    error = "",
    onSave,
  }: Props = $props();

  let editorOpen = $state(false);
  let draftDimensions = $state<ReviewDimensions>({});
  let localError = $state("");

  const normalizedDimensions = $derived(
    normalizeReviewDimensions(reviewDimensions),
  );
  const scoredDimensions = $derived(
    REVIEW_DIMENSION_OPTIONS.flatMap((option) => {
      const score = normalizedDimensions[option.key];
      return typeof score === "number" ? [{ ...option, score }] : [];
    }),
  );
  const hasSavedScores = $derived(hasReviewDimensions(normalizedDimensions));
  const effectiveError = $derived(localError || error);

  function openEditor() {
    if (pending) return;
    localError = "";
    draftDimensions = { ...normalizedDimensions };
    editorOpen = true;
  }

  function closeEditor() {
    if (pending) return;
    localError = "";
    editorOpen = false;
  }

  function setDraftDimension(key: ReviewDimensionKey, nextScore: number | null) {
    if (pending) return;
    const next: ReviewDimensions = { ...draftDimensions };
    if (nextScore === null) {
      delete next[key];
    } else {
      next[key] = nextScore;
    }
    draftDimensions = normalizeReviewDimensions(next);
  }

  async function handleSubmit(event: SubmitEvent) {
    event.preventDefault();
    if (pending) return;
    localError = "";
    const saved = await onSave({
      review_dimensions: normalizeReviewDimensions(draftDimensions),
    });
    if (saved) {
      editorOpen = false;
      localError = "";
    }
  }

  async function handleClearAll() {
    if (pending) return;
    localError = "";
    const saved = await onSave({
      review_dimensions: {},
    });
    if (saved) {
      draftDimensions = {};
      editorOpen = false;
    }
  }
</script>

<div
  class="grid gap-1.5"
  data-review-dimensions-controls={`history-${itemId}`}
>
  <div class="flex flex-wrap items-center gap-1.5">
    {#if hasSavedScores}
      <div
        class="flex flex-wrap items-center gap-1.5"
        data-review-dimensions-badges={`history-${itemId}`}
      >
        {#each scoredDimensions as entry (entry.key)}
          <span
            data-review-dimension-badge={`history-${itemId}-${entry.key}`}
            class="inline-flex min-h-7 max-w-full items-center gap-1 rounded-lg border border-primary-500/35 px-2 py-0.5 text-xs font-medium preset-tonal-primary"
          >
            <span class="opacity-80">{entry.label}:</span>
            <span>{formatReviewDimensionScore(entry.score)}★</span>
          </span>
        {/each}
      </div>
    {/if}
    <button
      type="button"
      data-review-dimensions-toggle={`history-${itemId}`}
      aria-disabled={pending}
      aria-busy={pending}
      aria-expanded={editorOpen}
      aria-controls={`review-dimensions-form-${itemId}`}
      aria-label={hasSavedScores
        ? `Edit review breakdown for ${bookTitle}`
        : `Add review breakdown for ${bookTitle}`}
      class={`btn btn-xs btn-reflow min-h-9 border ${
        editorOpen
          ? "border-primary-500/60 preset-tonal-primary"
          : "border-surface-400-600/40 preset-tonal-surface"
      }`}
      onclick={() => (editorOpen ? closeEditor() : openEditor())}
    >
      {editorOpen
        ? "Close"
        : hasSavedScores
          ? "Edit breakdown"
          : "Review breakdown"}
    </button>
  </div>

  {#if editorOpen}
    <form
      id={`review-dimensions-form-${itemId}`}
      novalidate
      aria-label={`Review breakdown for ${bookTitle}`}
      data-review-dimensions-form={`history-${itemId}`}
      class="mt-2 grid w-full gap-3 rounded-xl border border-surface-300-700/50 bg-surface-100-900/60 p-3 text-xs"
      onsubmit={(event) => void handleSubmit(event)}
    >
      <p class="text-[11px] leading-4 text-surface-600-400">
        Score any dimensions on the quarter-star scale. Changing these does not alter your overall star rating.
      </p>
      <div class="grid gap-2.5">
        {#each REVIEW_DIMENSION_OPTIONS as option (option.key)}
          <div class="grid gap-1">
            <span
              id={`history-dim-${itemId}-${option.key}-label`}
              class="text-[11px] font-semibold text-surface-800-200"
            >
              {option.label}
            </span>
            <StarRating
              size="sm"
              value={draftDimensions[option.key] ?? null}
              label={`${option.label} rating for ${bookTitle}`}
              labelledBy={`history-dim-${itemId}-${option.key}-label`}
              clearLabel={`Clear ${option.label.toLowerCase()} rating`}
              groupKey={`history-${itemId}-dim-${option.key}`}
              ariaDisabled={pending}
              busy={pending || undefined}
              onchange={(nextScore) => setDraftDimension(option.key, nextScore)}
            />
          </div>
        {/each}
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
        {#if hasSavedScores}
          <button
            type="button"
            data-review-dimensions-clear={`history-${itemId}`}
            aria-disabled={pending}
            class="btn btn-xs btn-reflow mr-auto min-h-9 border border-error-500/40 preset-tonal-error"
            onclick={() => void handleClearAll()}
          >
            Clear breakdown
          </button>
        {/if}
        <button
          type="button"
          aria-disabled={pending}
          class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
          onclick={closeEditor}
        >
          Cancel
        </button>
        <button
          type="submit"
          data-review-dimensions-save={`history-${itemId}`}
          aria-disabled={pending}
          aria-busy={pending}
          class="btn btn-xs btn-reflow min-h-9 preset-filled-primary-500"
        >
          {pending ? "Saving…" : "Save breakdown"}
        </button>
      </div>
    </form>
  {/if}
</div>
