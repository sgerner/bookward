<script lang="ts">
  import { tick } from "svelte";
  import {
    formatAwardBadgeText,
    HONOR_LEVEL_OPTIONS,
    MAX_AWARD_CATEGORY_LENGTH,
    MAX_AWARD_NAME_LENGTH,
    normalizeBookAwards,
    parseBookAwardPayload,
    type BookAward,
    type BookAwardInput,
    type HonorLevel,
  } from "#lib/book-awards.js";

  type Props = {
    itemId: number;
    scope: "shortlist" | "history" | "discover";
    bookTitle: string;
    awards?: readonly BookAward[];
    pending?: boolean;
    error?: string;
    onCreate: (input: BookAwardInput) => Promise<boolean>;
    onUpdate: (awardId: number, input: BookAwardInput) => Promise<boolean>;
    onDelete: (awardId: number) => Promise<boolean>;
  };

  let {
    itemId,
    scope,
    bookTitle,
    awards = [],
    pending = false,
    error = "",
    onCreate,
    onUpdate,
    onDelete,
  }: Props = $props();

  let editorOpen = $state(false);
  let editingAwardId = $state<number | null>(null);
  let awardName = $state("");
  let awardYear = $state("");
  let honorLevel = $state<HonorLevel>("winner");
  let category = $state("");
  let localError = $state("");

  const normalizedAwards = $derived(normalizeBookAwards(awards));
  const hasAwards = $derived(normalizedAwards.length > 0);
  const effectiveError = $derived(localError || error);

  function resetDraft() {
    editingAwardId = null;
    awardName = "";
    awardYear = "";
    honorLevel = "winner";
    category = "";
    localError = "";
  }

  function openEditorForNew() {
    if (pending) return;
    resetDraft();
    editorOpen = true;
  }

  function openEditorForAward(award: BookAward) {
    if (pending) return;
    editingAwardId = award.id;
    awardName = award.award_name;
    awardYear = award.award_year !== null ? String(award.award_year) : "";
    honorLevel = award.honor_level;
    category = award.category;
    localError = "";
    editorOpen = true;
  }

  async function restoreToggleFocus() {
    await tick();
    if (document.activeElement && document.activeElement !== document.body) {
      return;
    }
    document
      .querySelector<HTMLElement>(
        `[data-book-award-toggle="${scope}-${itemId}"]`,
      )
      ?.focus();
  }

  async function closeEditor() {
    if (pending) return;
    resetDraft();
    editorOpen = false;
    await restoreToggleFocus();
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
    const parsed = parseBookAwardPayload({
      award_name: awardName,
      award_year: awardYear.trim() ? awardYear.trim() : null,
      honor_level: honorLevel,
      category,
    });
    if (!parsed.ok) {
      localError = parsed.message;
      return;
    }
    const saved =
      editingAwardId !== null
        ? await onUpdate(editingAwardId, parsed.value)
        : await onCreate(parsed.value);
    if (saved) {
      resetDraft();
      editorOpen = false;
      await restoreToggleFocus();
    }
  }

  async function handleDelete(awardId: number) {
    if (pending) return;
    localError = "";
    const key = `${scope}-${itemId}`;
    const getDeleteButtons = () => [
      ...document.querySelectorAll<HTMLElement>(
        `[data-book-award-list="${key}"] [data-book-award-delete]`,
      ),
    ];
    const index = getDeleteButtons().findIndex(
      (el) => el.dataset.bookAwardDelete === `${key}-${awardId}`,
    );
    const ok = await onDelete(awardId);
    if (ok) {
      if (editingAwardId === awardId) {
        resetDraft();
      }
      await tick();
      if (!document.activeElement || document.activeElement === document.body) {
        const remaining = getDeleteButtons();
        const nextTarget =
          (index >= 0
            ? remaining[Math.min(index, remaining.length - 1)]
            : remaining[0]) ??
          document.querySelector<HTMLElement>(
            `[data-book-award-name="${key}"]`,
          ) ??
          document.querySelector<HTMLElement>(
            `[data-book-award-toggle="${key}"]`,
          );
        nextTarget?.focus();
      }
    }
  }
</script>

<div class="contents" data-book-award-controls={`${scope}-${itemId}`}>
  {#each normalizedAwards as award (award.id)}
    <span
      data-book-award-badge={`${scope}-${itemId}-${award.id}`}
      data-award-honor-level={award.honor_level}
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-lg border border-warning-500/45 px-2.5 py-1 text-xs font-medium preset-tonal-warning text-warning-950-50"
    >
      <span class="truncate max-w-56">{formatAwardBadgeText(award)}</span>
    </span>
  {/each}

  <button
    type="button"
    data-book-award-toggle={`${scope}-${itemId}`}
    aria-disabled={pending}
    aria-busy={pending}
    aria-expanded={editorOpen}
    aria-label={hasAwards
      ? `Manage awards for ${bookTitle}`
      : `Add award for ${bookTitle}`}
    class={`btn btn-xs btn-reflow min-h-9 border ${
      editorOpen
        ? "border-primary-500/60 preset-tonal-primary"
        : "border-surface-400-600/40 preset-tonal-surface"
    }`}
    onclick={() => (editorOpen ? void closeEditor() : openEditorForNew())}
  >
    {editorOpen ? "Close" : hasAwards ? "Edit awards" : "Awards"}
  </button>
</div>

{#if editorOpen}
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <form
    novalidate
    aria-label={`Book awards for ${bookTitle}`}
    data-book-award-form={`${scope}-${itemId}`}
    class="mt-2 grid w-full gap-2.5 rounded-xl border border-surface-300-700/50 bg-surface-100-900/60 p-3 text-xs"
    onkeydown={handleFormKeydown}
    onsubmit={(event) => void handleSubmit(event)}
  >
    {#if hasAwards}
      <div class="grid gap-1.5">
        <span class="text-[11px] font-semibold text-surface-700-300">
          Saved awards
        </span>
        <ul class="grid gap-1.5" data-book-award-list={`${scope}-${itemId}`}>
          {#each normalizedAwards as award (award.id)}
            <li
              class="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-surface-300-700/50 bg-surface-50-950/60 px-2.5 py-1.5"
            >
              <span class="min-w-0 flex-1 text-xs font-medium">
                {formatAwardBadgeText(award)}
              </span>
              <div class="flex items-center gap-1.5">
                <button
                  type="button"
                  data-book-award-edit={`${scope}-${itemId}-${award.id}`}
                  aria-disabled={pending}
                  aria-label={`Edit ${award.award_name} award for ${bookTitle}`}
                  class="btn btn-xs btn-reflow min-h-8 border border-surface-400-600/40 preset-tonal-surface"
                  onclick={() => openEditorForAward(award)}
                >
                  Edit
                </button>
                <button
                  type="button"
                  data-book-award-delete={`${scope}-${itemId}-${award.id}`}
                  aria-disabled={pending}
                  aria-label={`Remove ${award.award_name} award for ${bookTitle}`}
                  class="btn btn-xs btn-reflow min-h-8 border border-error-500/50 preset-tonal-error"
                  onclick={() => void handleDelete(award.id)}
                >
                  Remove
                </button>
              </div>
            </li>
          {/each}
        </ul>
      </div>
    {/if}

    <div class="flex flex-wrap items-center gap-2">
      <div class="min-w-44 flex-[2]">
        <label
          for={`award-name-${scope}-${itemId}`}
          class="mb-1 block text-[11px] font-semibold text-surface-700-300"
        >
          Award name
        </label>
        <input
          id={`award-name-${scope}-${itemId}`}
          data-book-award-name={`${scope}-${itemId}`}
          type="text"
          required
          maxlength={MAX_AWARD_NAME_LENGTH}
          placeholder="Booker Prize, Hugo Award, Pulitzer..."
          bind:value={awardName}
          aria-disabled={pending}
          class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
        />
      </div>
      <div class="min-w-24 flex-1">
        <label
          for={`award-year-${scope}-${itemId}`}
          class="mb-1 block text-[11px] font-semibold text-surface-700-300"
        >
          Year (optional)
        </label>
        <input
          id={`award-year-${scope}-${itemId}`}
          data-book-award-year={`${scope}-${itemId}`}
          type="text"
          inputmode="numeric"
          maxlength={4}
          placeholder="2025"
          bind:value={awardYear}
          aria-disabled={pending}
          class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
        />
      </div>
    </div>

    <div class="flex flex-wrap items-center gap-2">
      <div class="min-w-32 flex-1">
        <label
          for={`award-honor-${scope}-${itemId}`}
          class="mb-1 block text-[11px] font-semibold text-surface-700-300"
        >
          Honor level
        </label>
        <select
          id={`award-honor-${scope}-${itemId}`}
          data-book-award-honor={`${scope}-${itemId}`}
          bind:value={honorLevel}
          aria-disabled={pending}
          class="select min-h-9 w-full rounded-lg px-2 py-1 text-xs preset-tonal-surface"
        >
          {#each HONOR_LEVEL_OPTIONS as option (option.value)}
            <option value={option.value}>{option.label}</option>
          {/each}
        </select>
      </div>
      <div class="min-w-44 flex-[2]">
        <label
          for={`award-category-${scope}-${itemId}`}
          class="mb-1 block text-[11px] font-semibold text-surface-700-300"
        >
          Category (optional)
        </label>
        <input
          id={`award-category-${scope}-${itemId}`}
          data-book-award-category={`${scope}-${itemId}`}
          type="text"
          maxlength={MAX_AWARD_CATEGORY_LENGTH}
          placeholder="Best Novel, Fiction, Nonfiction..."
          bind:value={category}
          aria-disabled={pending}
          class="input min-h-9 w-full rounded-lg px-2.5 py-1 text-xs"
        />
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
      {#if editingAwardId !== null}
        <button
          type="button"
          data-book-award-new={`${scope}-${itemId}`}
          aria-disabled={pending}
          class="btn btn-xs btn-reflow min-h-9 border border-surface-400-600/40 preset-tonal-surface"
          onclick={() => {
            if (!pending) resetDraft();
          }}
        >
          New award
        </button>
      {/if}
      <button
        type="button"
        data-book-award-cancel={`${scope}-${itemId}`}
        aria-disabled={pending}
        class="btn btn-xs btn-reflow min-h-9 border border-surface-400-600/40 preset-tonal-surface"
        onclick={() => void closeEditor()}
      >
        Cancel
      </button>
      <button
        type="submit"
        data-book-award-save={`${scope}-${itemId}`}
        aria-disabled={pending}
        aria-busy={pending}
        class="btn btn-xs btn-reflow min-h-9 border border-primary-500/60 preset-filled-primary-500"
      >
        {pending
          ? "Saving..."
          : editingAwardId !== null
            ? "Update award"
            : "Add award"}
      </button>
    </div>
  </form>
{/if}
