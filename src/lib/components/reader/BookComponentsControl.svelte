<script lang="ts">
  import { tick } from "svelte";
  import {
    COMPONENT_TYPE_LABELS,
    COMPONENT_TYPE_OPTIONS,
    formatComponentProgressLabel,
    MAX_COMPONENT_NOTE_LENGTH,
    MAX_COMPONENT_TITLE_LENGTH,
    normalizeBookComponents,
    parseBookComponentPayload,
    type BookComponent,
    type BookComponentInput,
    type ComponentType,
  } from "#lib/book-components.js";
  import { QUARTER_STAR_RATINGS } from "#lib/reading-history-ratings.js";

  type Props = {
    itemId: number;
    scope: "shortlist" | "history" | "discover";
    bookTitle: string;
    components?: readonly BookComponent[];
    pending?: boolean;
    error?: string;
    onCreate: (input: BookComponentInput) => Promise<boolean>;
    onUpdate: (
      componentId: number,
      input: BookComponentInput,
    ) => Promise<boolean>;
    onReorder: (orderedIds: number[]) => Promise<boolean>;
    onDelete: (componentId: number) => Promise<boolean>;
  };

  let {
    itemId,
    scope,
    bookTitle,
    components = [],
    pending = false,
    error = "",
    onCreate,
    onUpdate,
    onReorder,
    onDelete,
  }: Props = $props();

  let panelOpen = $state(false);
  let formOpen = $state(false);
  let editingComponentId = $state<number | null>(null);
  let title = $state("");
  let componentType = $state<ComponentType | "">("");
  let isRead = $state(false);
  let completedAt = $state("");
  let rating = $state("");
  let note = $state("");
  let localError = $state("");

  const normalizedComponents = $derived(normalizeBookComponents(components));
  const hasComponents = $derived(normalizedComponents.length > 0);
  const progressLabel = $derived(
    formatComponentProgressLabel(normalizedComponents),
  );
  const effectiveError = $derived(localError || error);

  function resetDraft() {
    editingComponentId = null;
    title = "";
    componentType = "";
    isRead = false;
    completedAt = "";
    rating = "";
    note = "";
    localError = "";
  }

  function openPanel() {
    if (pending) return;
    localError = "";
    panelOpen = true;
    if (!hasComponents) {
      resetDraft();
      formOpen = true;
    }
  }

  async function restoreToggleFocus() {
    await tick();
    if (document.activeElement && document.activeElement !== document.body) {
      return;
    }
    document
      .querySelector<HTMLElement>(
        `[data-book-components-toggle="${scope}-${itemId}"]`,
      )
      ?.focus();
  }

  async function closePanel() {
    if (pending) return;
    resetDraft();
    formOpen = false;
    panelOpen = false;
    await restoreToggleFocus();
  }

  function openFormForNew() {
    if (pending) return;
    resetDraft();
    formOpen = true;
  }

  function openFormForEdit(component: BookComponent) {
    if (pending) return;
    editingComponentId = component.id;
    title = component.title;
    componentType = component.component_type ?? "";
    isRead = component.is_read;
    completedAt = component.completed_at ?? "";
    rating = component.rating !== null ? String(component.rating) : "";
    note = component.note;
    localError = "";
    formOpen = true;
  }

  function cancelForm() {
    if (pending) return;
    resetDraft();
    formOpen = false;
  }

  function handlePanelKeydown(event: KeyboardEvent) {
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
    if (formOpen && hasComponents) {
      cancelForm();
      return;
    }
    void closePanel();
  }

  async function handleToggleRead(component: BookComponent) {
    if (pending) return;
    localError = "";
    await onUpdate(component.id, {
      title: component.title,
      component_type: component.component_type,
      is_read: !component.is_read,
      completed_at: component.completed_at,
      rating: component.rating,
      note: component.note,
    });
  }

  async function handleMove(componentId: number, direction: -1 | 1) {
    if (pending) return;
    localError = "";
    const ids = normalizedComponents.map((entry) => entry.id);
    const index = ids.indexOf(componentId);
    const targetIndex = index + direction;
    if (index < 0 || targetIndex < 0 || targetIndex >= ids.length) return;
    const reordered = [...ids];
    const [moved] = reordered.splice(index, 1);
    reordered.splice(targetIndex, 0, moved);
    await onReorder(reordered);
  }

  async function handleSubmit(event: SubmitEvent) {
    event.preventDefault();
    if (pending) return;
    localError = "";
    const parsed = parseBookComponentPayload({
      title,
      component_type: componentType || null,
      is_read: isRead,
      completed_at: completedAt.trim() || null,
      rating: rating.trim() ? Number(rating) : null,
      note,
    });
    if (!parsed.ok) {
      localError = parsed.message;
      return;
    }
    const saved =
      editingComponentId !== null
        ? await onUpdate(editingComponentId, parsed.value)
        : await onCreate(parsed.value);
    if (saved) {
      resetDraft();
      formOpen = false;
    }
  }

  async function handleDelete(componentId: number) {
    if (pending) return;
    localError = "";
    const key = `${scope}-${itemId}`;
    const getDeleteButtons = () => [
      ...document.querySelectorAll<HTMLElement>(
        `[data-book-components-list="${key}"] [data-book-component-delete]`,
      ),
    ];
    const index = getDeleteButtons().findIndex(
      (el) => el.dataset.bookComponentDelete === `${key}-${componentId}`,
    );
    const ok = await onDelete(componentId);
    if (ok) {
      if (editingComponentId === componentId) {
        resetDraft();
        formOpen = false;
      }
      await tick();
      if (!document.activeElement || document.activeElement === document.body) {
        const remaining = getDeleteButtons();
        const nextTarget =
          (index >= 0
            ? remaining[Math.min(index, remaining.length - 1)]
            : remaining[0]) ??
          document.querySelector<HTMLElement>(
            `[data-book-components-add="${key}"]`,
          ) ??
          document.querySelector<HTMLElement>(
            `[data-book-components-toggle="${key}"]`,
          );
        nextTarget?.focus();
      }
    }
  }
</script>

<div class="contents" data-book-components-controls={`${scope}-${itemId}`}>
  {#if hasComponents}
    <span
      data-book-components-summary={`${scope}-${itemId}`}
      class="inline-flex min-h-9 max-w-full items-center gap-1 rounded-lg border border-secondary-500/45 px-2.5 py-1 text-xs font-medium preset-tonal-secondary text-secondary-950-50"
    >
      <span class="truncate">{progressLabel}</span>
    </span>
  {/if}

  <button
    type="button"
    data-book-components-toggle={`${scope}-${itemId}`}
    aria-disabled={pending}
    aria-busy={pending}
    aria-expanded={panelOpen}
    aria-label={hasComponents
      ? `Manage contents for ${bookTitle} (${progressLabel})`
      : `Add contents for ${bookTitle}`}
    class={`btn btn-xs btn-reflow min-h-9 border ${
      panelOpen
        ? "border-primary-500/60 preset-tonal-primary"
        : "border-surface-400-600/40 preset-tonal-surface"
    }`}
    onclick={() => (panelOpen ? void closePanel() : openPanel())}
  >
    {panelOpen ? "Close contents" : "Contents"}
  </button>
</div>

{#if panelOpen}
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <section
    aria-label={`Contents for ${bookTitle}`}
    data-book-components-panel={`${scope}-${itemId}`}
    class="mt-2 grid w-full gap-2.5 rounded-xl border border-surface-300-700/50 bg-surface-100-900/60 p-3 text-xs"
    onkeydown={handlePanelKeydown}
  >
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div class="flex flex-wrap items-center gap-2">
        <span class="text-[11px] font-semibold text-surface-700-300">
          Contents
        </span>
        {#if hasComponents}
          <span
            data-book-components-panel-summary={`${scope}-${itemId}`}
            class="rounded-md border border-secondary-500/40 px-2 py-0.5 text-[11px] font-medium preset-tonal-secondary"
          >
            {progressLabel}
          </span>
        {/if}
      </div>
      {#if !formOpen}
        <button
          type="button"
          data-book-components-add={`${scope}-${itemId}`}
          aria-disabled={pending}
          class="btn btn-xs btn-reflow min-h-8 border border-primary-500/50 preset-tonal-primary"
          onclick={openFormForNew}
        >
          Add piece
        </button>
      {/if}
    </div>

    {#if hasComponents}
      <ol
        class="grid gap-1.5"
        data-book-components-list={`${scope}-${itemId}`}
      >
        {#each normalizedComponents as component, idx (component.id)}
          <li
            data-book-component-row={`${scope}-${itemId}-${component.id}`}
            class="grid gap-1.5 rounded-lg border border-surface-300-700/50 bg-surface-50-950/60 px-2.5 py-2"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <div class="flex min-w-0 flex-1 items-center gap-2">
                <input
                  type="checkbox"
                  data-book-component-check={`${scope}-${itemId}-${component.id}`}
                  checked={component.is_read}
                  disabled={pending}
                  aria-label={`Mark "${component.title}" as ${component.is_read ? "unread" : "read"}`}
                  class="checkbox h-4 w-4 shrink-0"
                  onchange={() => void handleToggleRead(component)}
                />
                <span
                  class={`min-w-0 truncate text-xs font-medium ${
                    component.is_read ? "line-through opacity-75" : ""
                  }`}
                >
                  {component.title}
                </span>
                {#if component.component_type}
                  <span
                    class="rounded border border-surface-400-600/40 px-1.5 py-0.5 text-[10px] font-medium text-surface-700-300"
                  >
                    {COMPONENT_TYPE_LABELS[component.component_type]}
                  </span>
                {/if}
                {#if component.rating !== null}
                  <span
                    data-book-component-rating={`${scope}-${itemId}-${component.id}`}
                    class="rounded border border-warning-500/40 px-1.5 py-0.5 text-[10px] font-medium preset-tonal-warning"
                  >
                    {component.rating} ★
                  </span>
                {/if}
                {#if component.completed_at}
                  <span class="text-[11px] text-surface-600-400">
                    {component.completed_at}
                  </span>
                {/if}
              </div>

              <div class="flex items-center gap-1">
                {#if normalizedComponents.length > 1}
                  <button
                    type="button"
                    data-book-component-move-up={`${scope}-${itemId}-${component.id}`}
                    disabled={pending || idx === 0}
                    aria-label={`Move "${component.title}" up`}
                    class="btn btn-xs btn-reflow min-h-8 border border-surface-400-600/40 preset-tonal-surface"
                    onclick={() => void handleMove(component.id, -1)}
                  >
                    ↑
                  </button>
                  <button
                    type="button"
                    data-book-component-move-down={`${scope}-${itemId}-${component.id}`}
                    disabled={pending || idx === normalizedComponents.length - 1}
                    aria-label={`Move "${component.title}" down`}
                    class="btn btn-xs btn-reflow min-h-8 border border-surface-400-600/40 preset-tonal-surface"
                    onclick={() => void handleMove(component.id, 1)}
                  >
                    ↓
                  </button>
                {/if}
                <button
                  type="button"
                  data-book-component-edit={`${scope}-${itemId}-${component.id}`}
                  aria-disabled={pending}
                  aria-label={`Edit "${component.title}" in ${bookTitle}`}
                  class="btn btn-xs btn-reflow min-h-8 border border-surface-400-600/40 preset-tonal-surface"
                  onclick={() => openFormForEdit(component)}
                >
                  Edit
                </button>
                <button
                  type="button"
                  data-book-component-delete={`${scope}-${itemId}-${component.id}`}
                  aria-disabled={pending}
                  aria-label={`Remove "${component.title}" from ${bookTitle}`}
                  class="btn btn-xs btn-reflow min-h-8 border border-error-500/50 preset-tonal-error"
                  onclick={() => void handleDelete(component.id)}
                >
                  Remove
                </button>
              </div>
            </div>

            {#if component.note}
              <p
                data-book-component-note={`${scope}-${itemId}-${component.id}`}
                class="pl-6 text-[11px] text-surface-700-300"
              >
                {component.note}
              </p>
            {/if}
          </li>
        {/each}
      </ol>
    {:else if !formOpen}
      <p class="text-[11px] text-surface-600-400">
        No pieces added yet. Track individual stories, novellas, essays, or
        poems without affecting your book count.
      </p>
    {/if}

    {#if formOpen}
      <form
        novalidate
        aria-label={editingComponentId !== null
          ? `Edit piece in ${bookTitle}`
          : `Add piece to ${bookTitle}`}
        data-book-component-form={`${scope}-${itemId}`}
        class="grid gap-2 rounded-lg border border-surface-300-700/50 bg-surface-50-950/70 p-2.5"
        onsubmit={(event) => void handleSubmit(event)}
      >
        <div class="grid grid-cols-1 gap-2 sm:grid-cols-3">
          <label class="grid gap-1 sm:col-span-2">
            <span class="text-[11px] font-medium text-surface-700-300">
              Piece title
            </span>
            <input
              type="text"
              data-book-component-title-input={`${scope}-${itemId}`}
              maxlength={MAX_COMPONENT_TITLE_LENGTH}
              placeholder="e.g. Story of Your Life"
              bind:value={title}
              disabled={pending}
              class="input min-h-9 rounded-lg px-2.5 py-1 text-xs"
            />
          </label>

          <label class="grid gap-1">
            <span class="text-[11px] font-medium text-surface-700-300">
              Type (optional)
            </span>
            <select
              data-book-component-type-select={`${scope}-${itemId}`}
              bind:value={componentType}
              disabled={pending}
              class="select min-h-9 rounded-lg px-2 py-1 text-xs"
            >
              <option value="">Any type…</option>
              {#each COMPONENT_TYPE_OPTIONS as opt (opt.value)}
                <option value={opt.value}>{opt.label}</option>
              {/each}
            </select>
          </label>
        </div>

        <div class="grid grid-cols-1 gap-2 sm:grid-cols-3">
          <label class="flex min-h-9 items-center gap-2 pt-4">
            <input
              type="checkbox"
              data-book-component-read-checkbox={`${scope}-${itemId}`}
              bind:checked={isRead}
              disabled={pending}
              class="checkbox h-4 w-4"
            />
            <span class="text-xs font-medium">Read</span>
          </label>

          <label class="grid gap-1">
            <span class="text-[11px] font-medium text-surface-700-300">
              Date read (optional)
            </span>
            <input
              type="date"
              data-book-component-date-input={`${scope}-${itemId}`}
              bind:value={completedAt}
              disabled={pending}
              class="input min-h-9 rounded-lg px-2 py-1 text-xs"
            />
          </label>

          <label class="grid gap-1">
            <span class="text-[11px] font-medium text-surface-700-300">
              Rating (optional)
            </span>
            <select
              data-book-component-rating-select={`${scope}-${itemId}`}
              bind:value={rating}
              disabled={pending}
              class="select min-h-9 rounded-lg px-2 py-1 text-xs"
            >
              <option value="">Unrated</option>
              {#each QUARTER_STAR_RATINGS as star (star)}
                <option value={String(star)}>{star} ★</option>
              {/each}
            </select>
          </label>
        </div>

        <label class="grid gap-1">
          <span class="text-[11px] font-medium text-surface-700-300">
            Short note (optional)
          </span>
          <textarea
            rows={2}
            data-book-component-note-input={`${scope}-${itemId}`}
            maxlength={MAX_COMPONENT_NOTE_LENGTH}
            placeholder="Brief note or favorite moment…"
            bind:value={note}
            disabled={pending}
            class="textarea rounded-lg px-2.5 py-1.5 text-xs"
          ></textarea>
        </label>

        <div class="flex flex-wrap items-center justify-end gap-2">
          <button
            type="button"
            data-book-component-cancel={`${scope}-${itemId}`}
            disabled={pending}
            class="btn btn-xs btn-reflow min-h-8 border border-surface-400-600/40 preset-tonal-surface"
            onclick={() => (hasComponents ? cancelForm() : void closePanel())}
          >
            Cancel
          </button>
          <button
            type="submit"
            data-book-component-save={`${scope}-${itemId}`}
            disabled={pending}
            aria-busy={pending}
            class="btn btn-xs btn-reflow min-h-8 border border-primary-500/60 preset-filled-primary-500"
          >
            {editingComponentId !== null ? "Save piece" : "Add piece"}
          </button>
        </div>
      </form>
    {/if}

    {#if effectiveError}
      <p
        role="alert"
        data-book-components-error={`${scope}-${itemId}`}
        class="text-xs font-medium text-error-600-400"
      >
        {effectiveError}
      </p>
    {/if}
  </section>
{/if}
