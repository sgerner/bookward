<script lang="ts">
  import {
    MOOD_OPTIONS,
    PACE_OPTIONS,
    formatMoodLabel,
    formatPaceLabel,
    normalizeMoods,
    normalizePace,
    type BookMood,
    type BookMoodPaceMetadata,
    type BookPace,
  } from "#lib/mood-pace.js";

  type Props = {
    itemId: number;
    scope: "shortlist" | "history";
    bookTitle: string;
    moods?: readonly BookMood[];
    pace?: BookPace | null;
    pending?: boolean;
    error?: string;
    onSave: (input: BookMoodPaceMetadata) => Promise<boolean>;
  };

  let {
    itemId,
    scope,
    bookTitle,
    moods = [],
    pace = null,
    pending = false,
    error = "",
    onSave,
  }: Props = $props();

  let editorOpen = $state(false);
  let draftMoods = $state<BookMood[]>([]);
  let draftPace = $state<BookPace | null>(null);
  let localError = $state("");

  const normalizedMoods = $derived(normalizeMoods(moods));
  const normalizedPace = $derived(normalizePace(pace));
  const hasMetadata = $derived(
    normalizedMoods.length > 0 || normalizedPace !== null,
  );
  const effectiveError = $derived(localError || error);

  function openEditor() {
    if (pending) return;
    localError = "";
    draftMoods = [...normalizedMoods];
    draftPace = normalizedPace;
    editorOpen = true;
  }

  function closeEditor() {
    if (pending) return;
    localError = "";
    editorOpen = false;
  }

  function toggleDraftPace(nextPace: BookPace) {
    if (pending) return;
    draftPace = draftPace === nextPace ? null : nextPace;
  }

  function toggleDraftMood(mood: BookMood) {
    if (pending) return;
    if (draftMoods.includes(mood)) {
      draftMoods = draftMoods.filter((entry) => entry !== mood);
    } else {
      draftMoods = normalizeMoods([...draftMoods, mood]);
    }
  }

  async function handleSubmit(event: SubmitEvent) {
    event.preventDefault();
    if (pending) return;
    localError = "";

    const saved = await onSave({
      moods: normalizeMoods(draftMoods),
      pace: normalizePace(draftPace),
    });
    if (saved) {
      editorOpen = false;
      localError = "";
    }
  }

  async function handleClear() {
    if (pending) return;
    localError = "";
    const saved = await onSave({
      moods: [],
      pace: null,
    });
    if (saved) {
      draftMoods = [];
      draftPace = null;
      editorOpen = false;
    }
  }
</script>

<div class="contents" data-mood-pace-controls={`${scope}-${itemId}`}>
  {#if normalizedPace}
    <span
      data-pace-badge={`${scope}-${itemId}`}
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-lg border border-primary-500/35 px-2.5 py-1 text-xs font-medium preset-tonal-primary"
    >
      <span class="opacity-75">Pace:</span>
      <span>{formatPaceLabel(normalizedPace)}</span>
    </span>
  {/if}
  {#each normalizedMoods as mood (mood)}
    <span
      data-mood-badge={`${scope}-${itemId}-${mood}`}
      class="inline-flex min-h-9 max-w-full items-center rounded-lg border border-surface-400-600/40 px-2.5 py-1 text-xs font-medium preset-tonal-surface"
    >
      {formatMoodLabel(mood)}
    </span>
  {/each}

  <button
    type="button"
    data-mood-pace-toggle={`${scope}-${itemId}`}
    aria-disabled={pending}
    aria-busy={pending}
    aria-expanded={editorOpen}
    aria-label={hasMetadata
      ? `Edit mood and pace tags for ${bookTitle}`
      : `Add mood and pace tags for ${bookTitle}`}
    class={`btn btn-xs btn-reflow min-h-9 border ${
      editorOpen
        ? "border-primary-500/60 preset-tonal-primary"
        : "border-surface-400-600/40 preset-tonal-surface"
    }`}
    onclick={() => (editorOpen ? closeEditor() : openEditor())}
  >
    {editorOpen
      ? "Close"
      : hasMetadata
        ? "Edit mood & pace"
        : "Mood & pace"}
  </button>
</div>

{#if editorOpen}
  <form
    novalidate
    aria-label={`Mood and pace tags for ${bookTitle}`}
    data-mood-pace-form={`${scope}-${itemId}`}
    class="mt-2 grid w-full gap-2.5 rounded-xl border border-surface-300-700/50 bg-surface-100-900/60 p-3 text-xs"
    onsubmit={(event) => void handleSubmit(event)}
  >
    <div class="grid gap-1.5">
      <span class="text-[11px] font-semibold text-surface-700-300">Pace</span>
      <div
        role="group"
        aria-label={`Pace for ${bookTitle}`}
        class="flex flex-wrap gap-1.5"
      >
        {#each PACE_OPTIONS as option (option.value)}
          {@const selected = draftPace === option.value}
          <button
            type="button"
            data-pace-option={`${scope}-${itemId}-${option.value}`}
            aria-pressed={selected}
            aria-disabled={pending}
            class={`btn btn-xs btn-reflow min-h-9 border ${
              selected
                ? "border-primary-500/70 preset-filled-primary-500"
                : "border-surface-400-600/40 preset-tonal-surface"
            }`}
            onclick={() => toggleDraftPace(option.value)}
          >
            {option.label}
          </button>
        {/each}
      </div>
    </div>

    <div class="grid gap-1.5">
      <span class="text-[11px] font-semibold text-surface-700-300">Moods</span>
      <div
        role="group"
        aria-label={`Moods for ${bookTitle}`}
        class="flex flex-wrap gap-1.5"
      >
        {#each MOOD_OPTIONS as option (option.value)}
          {@const selected = draftMoods.includes(option.value)}
          <button
            type="button"
            data-mood-option={`${scope}-${itemId}-${option.value}`}
            aria-pressed={selected}
            aria-disabled={pending}
            class={`btn btn-xs btn-reflow min-h-9 border ${
              selected
                ? "border-primary-500/70 preset-filled-primary-500"
                : "border-surface-400-600/40 preset-tonal-surface"
            }`}
            onclick={() => toggleDraftMood(option.value)}
          >
            {option.label}
          </button>
        {/each}
      </div>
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
      {#if hasMetadata}
        <button
          type="button"
          data-mood-pace-clear={`${scope}-${itemId}`}
          aria-disabled={pending}
          class="btn btn-xs btn-reflow mr-auto min-h-9 border border-error-500/40 preset-tonal-error"
          onclick={() => void handleClear()}
        >
          Clear mood & pace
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
        data-mood-pace-save={`${scope}-${itemId}`}
        aria-disabled={pending}
        aria-busy={pending}
        class="btn btn-xs btn-reflow min-h-9 preset-filled-primary-500"
      >
        {pending ? "Saving…" : "Save mood & pace"}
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
