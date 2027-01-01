<script lang="ts">
  import {
    ArrowDown,
    ArrowUp,
    Pencil,
    Plus,
    RefreshCw,
    SlidersHorizontal,
    Trash,
  } from "@lucide/svelte";
  import { onMount, tick, untrack } from "svelte";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";
  import {
    clientFetchErrorMessage,
    payloadErrorMessage,
  } from "#lib/client-errors.js";
  import {
    CUSTOM_FIELD_TYPES,
    CUSTOM_FIELD_TYPE_LABELS,
    MAX_CUSTOM_FIELD_DEFINITIONS,
    MAX_CUSTOM_FIELD_LABEL_LENGTH,
    MAX_CUSTOM_FIELD_OPTIONS,
    normalizeCustomFieldDefinition,
    normalizeCustomFieldDefinitions,
    parseSelectOptionsInput,
    type CustomFieldDefinition,
    type CustomFieldType,
  } from "#lib/custom-fields.js";

  type Props = {
    hidden?: boolean;
    paused?: boolean;
    profileHeaders?: Record<string, string>;
    onDefinitionsChange?: (definitions: CustomFieldDefinition[]) => void;
  };

  let {
    hidden = false,
    paused = false,
    profileHeaders = {},
    onDefinitionsChange,
  }: Props = $props();

  let definitions = $state<CustomFieldDefinition[]>([]);
  let maxDefinitions = $state(MAX_CUSTOM_FIELD_DEFINITIONS);
  let loading = $state(false);
  let pending = $state(false);
  let error = $state("");
  let loadError = $state("");
  let notice = $state("");
  let activeLoadController: AbortController | null = null;
  let activeLoadSeq = 0;
  let activeProfileGeneration = 0;

  // Create form state
  let newLabel = $state("");
  let newType = $state<CustomFieldType>("text");
  let newOptionsText = $state("");

  // Edit state
  let editingId = $state<number | null>(null);
  let editLabel = $state("");
  let editOptionsText = $state("");

  // Delete confirmation state
  let confirmingDeleteId = $state<number | null>(null);

  const atLimit = $derived(definitions.length >= maxDefinitions);

  function captureMutationContext() {
    const profile = profileHeaders["x-bookward-profile"] ?? "";
    return {
      generation: activeProfileGeneration,
      profile,
      headers: { ...profileHeaders },
    };
  }

  function isCurrentMutation(generation: number, profile: string) {
    return (
      generation === activeProfileGeneration &&
      profile === (profileHeaders["x-bookward-profile"] ?? "")
    );
  }

  function notifyParent(next: CustomFieldDefinition[]) {
    definitions = next;
    loadError = "";
    onDefinitionsChange?.(next);
  }

  async function loadDefinitions() {
    activeLoadController?.abort();
    const controller = new AbortController();
    activeLoadController = controller;
    const seq = ++activeLoadSeq;
    const capturedProfile = profileHeaders["x-bookward-profile"] ?? "";
    const headers = { ...profileHeaders };
    loading = true;
    loadError = "";
    try {
      const response = await fetch("/api/custom-fields", {
        headers,
        signal: controller.signal,
      });
      const payload = await response.json().catch(() => null);
      if (
        controller.signal.aborted ||
        seq !== activeLoadSeq ||
        capturedProfile !== (profileHeaders["x-bookward-profile"] ?? "")
      ) {
        return;
      }
      if (!response.ok) {
        loadError = payloadErrorMessage(
          payload,
          "Custom fields could not be loaded.",
        );
        return;
      }
      if (typeof payload?.max_definitions === "number") {
        maxDefinitions = payload.max_definitions;
      }
      notifyParent(normalizeCustomFieldDefinitions(payload?.definitions));
    } catch (err) {
      if (
        controller.signal.aborted ||
        seq !== activeLoadSeq ||
        capturedProfile !== (profileHeaders["x-bookward-profile"] ?? "")
      ) {
        return;
      }
      loadError = clientFetchErrorMessage(
        err,
        "Custom fields could not be loaded.",
      );
    } finally {
      if (seq === activeLoadSeq) {
        if (activeLoadController === controller) {
          activeLoadController = null;
        }
        loading = false;
      }
    }
  }

  // Derived so a workspace reload for the same profile keeps open edits.
  const activeProfileId = $derived(profileHeaders["x-bookward-profile"] ?? "");

  $effect(() => {
    void activeProfileId;
    const generation = ++activeProfileGeneration;
    definitions = [];
    pending = false;
    editingId = null;
    editLabel = "";
    editOptionsText = "";
    confirmingDeleteId = null;
    error = "";
    loadError = "";
    notice = "";
    untrack(() => {
      void loadDefinitions();
    });
    return () => {
      activeLoadController?.abort();
      activeLoadController = null;
      activeLoadSeq += 1;
      if (activeProfileGeneration === generation) {
        activeProfileGeneration += 1;
      }
    };
  });

  async function handleCreate(event: SubmitEvent) {
    event.preventDefault();
    if (pending || atLimit) return;
    const trimmedLabel = newLabel.trim();
    if (!trimmedLabel) {
      error = "Enter a label for the custom field.";
      return;
    }
    const options =
      newType === "select" ? parseSelectOptionsInput(newOptionsText) : [];
    if (newType === "select" && options.length === 0) {
      error = "Add at least one option for a select field.";
      return;
    }
    if (options.length > MAX_CUSTOM_FIELD_OPTIONS) {
      error = `Select fields support at most ${MAX_CUSTOM_FIELD_OPTIONS} options.`;
      return;
    }

    const mutation = captureMutationContext();
    pending = true;
    error = "";
    notice = "";
    try {
      const response = await fetch("/api/custom-fields", {
        method: "POST",
        headers: { "content-type": "application/json", ...mutation.headers },
        body: JSON.stringify({
          label: trimmedLabel,
          field_type: newType,
          options: newType === "select" ? options : undefined,
        }),
      });
      const payload = await response.json().catch(() => null);
      if (!isCurrentMutation(mutation.generation, mutation.profile)) return;
      if (!response.ok) {
        error = payloadErrorMessage(
          payload,
          "Custom field could not be created.",
        );
        return;
      }
      const created = normalizeCustomFieldDefinition(payload);
      if (created) {
        notifyParent([...definitions, created]);
      } else {
        await loadDefinitions();
        if (!isCurrentMutation(mutation.generation, mutation.profile)) return;
      }
      if (!isCurrentMutation(mutation.generation, mutation.profile)) return;
      newLabel = "";
      newType = "text";
      newOptionsText = "";
      notice = `Added custom field "${trimmedLabel}".`;
    } catch (err) {
      if (!isCurrentMutation(mutation.generation, mutation.profile)) return;
      error = clientFetchErrorMessage(
        err,
        "Custom field could not be created.",
      );
    } finally {
      if (isCurrentMutation(mutation.generation, mutation.profile)) {
        pending = false;
      }
    }
  }

  async function focusCustomFieldsControl(
    selector?: string | null,
    options?: { selectText?: boolean },
  ) {
    await tick();
    if (typeof document === "undefined") return;
    const section = document.getElementById("custom-fields-settings");
    if (!section) return;

    const canFocus = (el: Element | null): el is HTMLElement => {
      if (!(el instanceof HTMLElement)) return false;
      if (
        (el instanceof HTMLInputElement ||
          el instanceof HTMLButtonElement ||
          el instanceof HTMLSelectElement ||
          el instanceof HTMLTextAreaElement) &&
        el.disabled
      ) {
        return false;
      }
      return true;
    };

    if (selector) {
      const target = section.querySelector(selector);
      if (canFocus(target)) {
        target.focus();
        if (options?.selectText && target instanceof HTMLInputElement) {
          target.select();
        }
        return;
      }
    }

    const newLabelInput = section.querySelector("#new-custom-field-label");
    if (canFocus(newLabelInput)) {
      newLabelInput.focus();
      return;
    }

    section.focus();
  }

  function startEdit(field: CustomFieldDefinition) {
    if (pending) return;
    confirmingDeleteId = null;
    editingId = field.id;
    editLabel = field.label;
    editOptionsText = field.options.join("\n");
    error = "";
    notice = "";
    void focusCustomFieldsControl(`#edit-custom-field-label-${field.id}`, {
      selectText: true,
    });
  }

  function cancelEdit(fieldId: number | null = editingId) {
    if (pending) return;
    editingId = null;
    editLabel = "";
    editOptionsText = "";
    error = "";
    void focusCustomFieldsControl(
      fieldId !== null ? `[data-custom-field-edit="${fieldId}"]` : null,
    );
  }

  function handleEditKeydown(event: KeyboardEvent, fieldId: number) {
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
    cancelEdit(fieldId);
  }

  function startDeleteConfirm(fieldId: number) {
    if (pending) return;
    editingId = null;
    confirmingDeleteId = fieldId;
    void focusCustomFieldsControl(
      `[data-custom-field-cancel-delete="${fieldId}"]`,
    );
  }

  function cancelDeleteConfirm(fieldId: number | null = confirmingDeleteId) {
    if (pending) return;
    confirmingDeleteId = null;
    void focusCustomFieldsControl(
      fieldId !== null ? `[data-custom-field-delete="${fieldId}"]` : null,
    );
  }

  function handleDeleteConfirmKeydown(event: KeyboardEvent, fieldId: number) {
    if (
      event.key !== "Escape" ||
      event.isComposing ||
      event.defaultPrevented ||
      pending ||
      confirmingDeleteId !== fieldId
    ) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    cancelDeleteConfirm(fieldId);
  }

  async function saveEdit(field: CustomFieldDefinition) {
    if (pending) return;
    const trimmedLabel = editLabel.trim();
    if (!trimmedLabel) {
      error = "Custom field label cannot be empty.";
      return;
    }
    const options =
      field.field_type === "select"
        ? parseSelectOptionsInput(editOptionsText)
        : undefined;
    if (field.field_type === "select" && (!options || options.length === 0)) {
      error = "Select fields require at least one option.";
      return;
    }

    let saved = false;
    const mutation = captureMutationContext();
    pending = true;
    error = "";
    notice = "";
    try {
      const response = await fetch(`/api/custom-fields/${field.id}`, {
        method: "PUT",
        headers: { "content-type": "application/json", ...mutation.headers },
        body: JSON.stringify({
          label: trimmedLabel,
          ...(field.field_type === "select" ? { options } : {}),
        }),
      });
      const payload = await response.json().catch(() => null);
      if (!isCurrentMutation(mutation.generation, mutation.profile)) return;
      if (!response.ok) {
        error = payloadErrorMessage(
          payload,
          "Custom field could not be updated.",
        );
        return;
      }
      const updated = normalizeCustomFieldDefinition(payload);
      if (updated) {
        notifyParent(
          definitions.map((item) => (item.id === updated.id ? updated : item)),
        );
      } else {
        await loadDefinitions();
        if (!isCurrentMutation(mutation.generation, mutation.profile)) return;
      }
      editingId = null;
      notice = `Updated custom field "${trimmedLabel}".`;
      saved = true;
    } catch (err) {
      if (!isCurrentMutation(mutation.generation, mutation.profile)) return;
      error = clientFetchErrorMessage(
        err,
        "Custom field could not be updated.",
      );
    } finally {
      if (isCurrentMutation(mutation.generation, mutation.profile)) {
        pending = false;
      }
    }
    if (saved && isCurrentMutation(mutation.generation, mutation.profile)) {
      await focusCustomFieldsControl(`[data-custom-field-edit="${field.id}"]`);
    }
  }

  async function moveField(index: number, direction: -1 | 1) {
    if (pending) return;
    const target = index + direction;
    if (target < 0 || target >= definitions.length) return;
    const nextOrder = [...definitions];
    const [moved] = nextOrder.splice(index, 1);
    nextOrder.splice(target, 0, moved);

    const mutation = captureMutationContext();
    pending = true;
    error = "";
    notice = "";
    try {
      const response = await fetch("/api/custom-fields/reorder", {
        method: "PUT",
        headers: { "content-type": "application/json", ...mutation.headers },
        body: JSON.stringify({
          ordered_ids: nextOrder.map((item) => item.id),
        }),
      });
      const payload = await response.json().catch(() => null);
      if (!isCurrentMutation(mutation.generation, mutation.profile)) return;
      if (!response.ok) {
        error = payloadErrorMessage(
          payload,
          "Custom fields could not be reordered.",
        );
        return;
      }
      notifyParent(normalizeCustomFieldDefinitions(payload?.definitions));
      notice = `Moved "${moved.label}".`;
    } catch (err) {
      if (!isCurrentMutation(mutation.generation, mutation.profile)) return;
      error = clientFetchErrorMessage(
        err,
        "Custom fields could not be reordered.",
      );
    } finally {
      if (isCurrentMutation(mutation.generation, mutation.profile)) {
        pending = false;
      }
    }
  }

  async function confirmDelete(field: CustomFieldDefinition) {
    if (pending) return;
    const deletedIndex = definitions.findIndex((item) => item.id === field.id);
    let deleted = false;
    let nextFocusSelector: string | null = null;
    const mutation = captureMutationContext();
    pending = true;
    error = "";
    notice = "";
    try {
      const response = await fetch(`/api/custom-fields/${field.id}`, {
        method: "DELETE",
        headers: mutation.headers,
      });
      const payload = await response.json().catch(() => null);
      if (!isCurrentMutation(mutation.generation, mutation.profile)) return;
      if (!response.ok) {
        error = payloadErrorMessage(
          payload,
          "Custom field could not be deleted.",
        );
        return;
      }
      confirmingDeleteId = null;
      if (editingId === field.id) {
        editingId = null;
      }
      const remaining = definitions.filter((item) => item.id !== field.id);
      notifyParent(remaining);
      notice = `Deleted custom field "${field.label}" and its book values.`;
      if (remaining.length > 0) {
        const targetIndex =
          deletedIndex >= 0
            ? Math.min(deletedIndex, remaining.length - 1)
            : 0;
        nextFocusSelector = `[data-custom-field-delete="${remaining[targetIndex].id}"]`;
      }
      deleted = true;
    } catch (err) {
      if (!isCurrentMutation(mutation.generation, mutation.profile)) return;
      error = clientFetchErrorMessage(
        err,
        "Custom field could not be deleted.",
      );
    } finally {
      if (isCurrentMutation(mutation.generation, mutation.profile)) {
        pending = false;
      }
    }
    if (deleted && isCurrentMutation(mutation.generation, mutation.profile)) {
      await focusCustomFieldsControl(nextFocusSelector);
    }
  }
</script>

<section
  id="custom-fields-settings"
  {hidden}
  aria-labelledby="settings-custom-fields-heading"
  tabindex="-1"
  data-custom-fields-manager
  class="card bg-surface-50-950/60 p-5 sm:p-6 lg:col-span-2"
>
  <StatusRegion message={notice} immediate {paused} />
  <StatusRegion role="alert" message={error || loadError} immediate {paused} />

  <div class="mb-5 flex items-start gap-3">
    <span class="grid size-10 shrink-0 place-items-center preset-tonal-primary">
      <SlidersHorizontal size={19} aria-hidden="true" />
    </span>
    <div class="min-w-0 flex-1">
      <div class="flex flex-wrap items-center gap-3">
        <h2
          id="settings-custom-fields-heading"
          class="text-reflow text-lg font-semibold text-surface-950-50"
        >
          Custom fields
        </h2>
        <span class="badge preset-tonal-surface text-xs">
          {definitions.length} / {maxDefinitions}
        </span>
      </div>
      <p class="mt-1 text-sm leading-6 text-surface-700-300">
        Define personal typed attributes—such as signed copies, book club months, or gift provenance—to edit on any book, search, filter, and export.
      </p>
    </div>
  </div>

  {#if error || (loadError && definitions.length > 0)}
    <p
      role="alert"
      data-custom-fields-error
      class="mb-4 rounded-lg border border-error-500/40 bg-error-500/10 px-3 py-2 text-xs font-medium text-error-700-300"
    >
      {error || loadError}
    </p>
  {/if}

  {#if notice}
    <p
      data-custom-fields-notice
      class="mb-4 rounded-lg border border-success-500/40 bg-success-500/10 px-3 py-2 text-xs font-medium text-success-700-300"
    >
      {notice}
    </p>
  {/if}

  <form
    onsubmit={handleCreate}
    aria-label="Create custom field"
    data-custom-field-create-form
    class="mb-6 grid gap-3 rounded-xl border border-surface-300-700/60 bg-surface-100-900/50 p-4 sm:grid-cols-12 sm:items-end"
  >
    <div class="sm:col-span-5">
      <label
        for="new-custom-field-label"
        class="mb-1 block text-xs font-semibold text-surface-900-100"
      >
        Field label
      </label>
      <input
        id="new-custom-field-label"
        type="text"
        maxlength={MAX_CUSTOM_FIELD_LABEL_LENGTH}
        placeholder="e.g. Signed copy, Book club, Gift giver"
        bind:value={newLabel}
        disabled={pending || atLimit}
        class="input min-h-11 w-full rounded-lg px-3 text-sm preset-tonal-surface"
      />
    </div>

    <div class="sm:col-span-4">
      <label
        for="new-custom-field-type"
        class="mb-1 block text-xs font-semibold text-surface-900-100"
      >
        Field type
      </label>
      <select
        id="new-custom-field-type"
        bind:value={newType}
        disabled={pending || atLimit}
        class="select min-h-11 w-full rounded-lg px-3 text-sm preset-tonal-surface"
      >
        {#each CUSTOM_FIELD_TYPES as typeKey (typeKey)}
          <option value={typeKey}>{CUSTOM_FIELD_TYPE_LABELS[typeKey]}</option>
        {/each}
      </select>
    </div>

    <div class="sm:col-span-3">
      <button
        type="submit"
        data-custom-field-create-submit
        disabled={pending || atLimit}
        aria-busy={pending}
        class="btn btn-reflow min-h-11 w-full preset-filled-primary-500"
      >
        <Plus size={15} aria-hidden="true" />
        Add field
      </button>
    </div>

    {#if newType === "select"}
      <div class="sm:col-span-12">
        <label
          for="new-custom-field-options"
          class="mb-1 block text-xs font-semibold text-surface-900-100"
        >
          Options (one per line or comma-separated, up to {MAX_CUSTOM_FIELD_OPTIONS})
        </label>
        <textarea
          id="new-custom-field-options"
          rows="3"
          placeholder="January 2026&#10;February 2026&#10;March 2026"
          bind:value={newOptionsText}
          disabled={pending || atLimit}
          class="textarea w-full rounded-lg px-3 py-2 text-sm preset-tonal-surface"
        ></textarea>
      </div>
    {/if}
  </form>

  {#if loading && definitions.length === 0}
    <p class="text-sm text-surface-700-300" data-custom-fields-loading>
      Loading custom fields…
    </p>
  {:else if loadError && definitions.length === 0}
    <div class="space-y-3" data-custom-fields-load-error>
      <InlineAlert message={loadError} />
      <button
        type="button"
        data-custom-fields-retry
        class="btn btn-sm min-h-9 preset-tonal-surface"
        onclick={() => void loadDefinitions()}
      >
        <RefreshCw size={14} aria-hidden="true" /> Try again
      </button>
    </div>
  {:else if definitions.length === 0}
    <p class="text-sm text-surface-700-300" data-custom-fields-empty>
      No custom fields defined yet. Add one above to start tracking personal book attributes.
    </p>
  {:else}
    <ul class="grid gap-2.5" data-custom-fields-list>
      {#each definitions as field, index (field.id)}
        <li
          data-custom-field-item={field.slug}
          class="rounded-xl border border-surface-300-700/60 bg-surface-100-900/40 p-3.5"
        >
          {#if editingId === field.id}
            <!-- svelte-ignore a11y_no_static_element_interactions -->
            <div
              class="grid gap-3"
              onkeydown={(event) => handleEditKeydown(event, field.id)}
            >
              <div>
                <label
                  for={`edit-custom-field-label-${field.id}`}
                  class="mb-1 block text-xs font-semibold text-surface-900-100"
                >
                  Rename field
                </label>
                <input
                  id={`edit-custom-field-label-${field.id}`}
                  type="text"
                  maxlength={MAX_CUSTOM_FIELD_LABEL_LENGTH}
                  bind:value={editLabel}
                  disabled={pending}
                  class="input min-h-10 w-full rounded-lg px-3 text-sm preset-tonal-surface"
                />
              </div>

              {#if field.field_type === "select"}
                <div>
                  <label
                    for={`edit-custom-field-options-${field.id}`}
                    class="mb-1 block text-xs font-semibold text-surface-900-100"
                  >
                    Select options (one per line or comma-separated)
                  </label>
                  <textarea
                    id={`edit-custom-field-options-${field.id}`}
                    rows="3"
                    bind:value={editOptionsText}
                    disabled={pending}
                    class="textarea w-full rounded-lg px-3 py-2 text-sm preset-tonal-surface"
                  ></textarea>
                </div>
              {/if}

              <div class="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  data-custom-field-save-edit={field.id}
                  disabled={pending}
                  onclick={() => void saveEdit(field)}
                  class="btn btn-sm btn-reflow min-h-9 preset-filled-primary-500"
                >
                  Save changes
                </button>
                <button
                  type="button"
                  disabled={pending}
                  onclick={() => cancelEdit(field.id)}
                  class="btn btn-sm btn-reflow min-h-9 preset-tonal-surface"
                >
                  Cancel
                </button>
              </div>
            </div>
          {:else}
            <div class="flex flex-wrap items-center justify-between gap-3">
              <div class="min-w-0 flex-1">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="text-sm font-semibold text-surface-950-50">
                    {field.label}
                  </span>
                  <span class="badge preset-tonal-secondary text-xs">
                    {CUSTOM_FIELD_TYPE_LABELS[field.field_type]}
                  </span>
                  <span class="font-mono text-xs text-surface-600-400">
                    {field.slug}
                  </span>
                </div>
                {#if field.field_type === "select" && field.options.length > 0}
                  <p class="mt-1 text-xs text-surface-700-300">
                    Options: {field.options.join(", ")}
                  </p>
                {/if}
              </div>

              <div class="flex flex-wrap items-center gap-1.5">
                <button
                  type="button"
                  aria-label={`Move ${field.label} up`}
                  disabled={pending || index === 0}
                  onclick={() => void moveField(index, -1)}
                  class="btn btn-xs min-h-9 preset-tonal-surface"
                >
                  <ArrowUp size={14} aria-hidden="true" />
                </button>
                <button
                  type="button"
                  aria-label={`Move ${field.label} down`}
                  disabled={pending || index === definitions.length - 1}
                  onclick={() => void moveField(index, 1)}
                  class="btn btn-xs min-h-9 preset-tonal-surface"
                >
                  <ArrowDown size={14} aria-hidden="true" />
                </button>
                <button
                  type="button"
                  aria-label={`Edit custom field ${field.label}`}
                  data-custom-field-edit={field.id}
                  disabled={pending}
                  onclick={() => startEdit(field)}
                  class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
                >
                  <Pencil size={13} aria-hidden="true" />
                  Edit
                </button>
                {#if confirmingDeleteId === field.id}
                  <!-- svelte-ignore a11y_no_static_element_interactions -->
                  <div
                    class="contents"
                    onkeydown={(event) =>
                      handleDeleteConfirmKeydown(event, field.id)}
                  >
                    <button
                      type="button"
                      aria-label={`Confirm delete custom field ${field.label}`}
                      data-custom-field-confirm-delete={field.id}
                      disabled={pending}
                      onclick={() => void confirmDelete(field)}
                      class="btn btn-xs btn-reflow min-h-9 preset-filled-error-500"
                    >
                      Confirm delete
                    </button>
                    <button
                      type="button"
                      data-custom-field-cancel-delete={field.id}
                      disabled={pending}
                      onclick={() => cancelDeleteConfirm(field.id)}
                      class="btn btn-xs btn-reflow min-h-9 preset-tonal-surface"
                    >
                      Cancel
                    </button>
                  </div>
                {:else}
                  <button
                    type="button"
                    aria-label={`Delete custom field ${field.label}`}
                    data-custom-field-delete={field.id}
                    disabled={pending}
                    onclick={() => startDeleteConfirm(field.id)}
                    class="btn btn-xs btn-reflow min-h-9 preset-tonal-error"
                  >
                    <Trash size={13} aria-hidden="true" />
                    Delete
                  </button>
                {/if}
              </div>
            </div>
            {#if confirmingDeleteId === field.id}
              <p class="mt-2 text-xs text-error-700-300">
                Deleting "{field.label}" permanently removes its saved values across all books.
              </p>
            {/if}
          {/if}
        </li>
      {/each}
    </ul>
  {/if}
</section>
