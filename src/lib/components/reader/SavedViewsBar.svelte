<script lang="ts">
  import { enhance } from "$app/forms";
  import type { SubmitFunction } from "$app/forms";
  import { BookmarkPlus, Pencil, X } from "@lucide/svelte";
  import { tick } from "svelte";
  import ProfileField from "#lib/components/ProfileField.svelte";
  import {
    MAX_FILTER_PRESET_NAME_LENGTH,
    doesPresetMatchCurrentFilters,
    validateNewFilterPreset,
    validateUpdatedFilterPreset,
    type FilterPresetView,
    type SavedFilterPreset,
    type SavedFilterPresetFilters,
  } from "#lib/filter-presets.js";

  let {
    view,
    profileId,
    allPresets,
    currentFilters,
    presetCounts = undefined,
    fallbackSourceId = null,
    saveBlockedReason = "",
    isPending,
    setPending,
    onApply,
  }: {
    view: FilterPresetView;
    profileId: string | undefined;
    allPresets: readonly SavedFilterPreset[];
    currentFilters: SavedFilterPresetFilters;
    presetCounts?: ReadonlyMap<string, number> | Readonly<Record<string, number>>;
    fallbackSourceId?: number | null;
    saveBlockedReason?: string;
    isPending: (key: string) => boolean;
    setPending: (key: string) => SubmitFunction;
    onApply: (preset: SavedFilterPreset) => void;
  } = $props();

  let formOpen = $state(false);
  let nameDraft = $state("");
  let formError = $state("");
  let nameInputEl = $state<HTMLInputElement | null>(null);
  let editingPresetId = $state<string | null>(null);
  let editNameDraft = $state("");
  let editOverwriteFilters = $state(false);
  let editNameInputEl = $state<HTMLInputElement | null>(null);
  let lastView = $state<FilterPresetView | null>(null);
  let lastBlockedReason = $state("");

  const viewPresets = $derived(
    allPresets.filter((preset) => preset.view === view),
  );
  const editingPreset = $derived(
    editingPresetId
      ? (viewPresets.find((preset) => preset.id === editingPresetId) ?? null)
      : null,
  );
  const serializedFilters = $derived(JSON.stringify(currentFilters));
  const serializedEditFilters = $derived(
    editingPreset
      ? JSON.stringify(
          editOverwriteFilters ? currentFilters : editingPreset.filters,
        )
      : serializedFilters,
  );

  function countForPreset(presetId: string): number | null {
    if (!presetCounts) return null;
    if (presetCounts instanceof Map) {
      const value = presetCounts.get(presetId);
      return typeof value === "number" ? value : null;
    }
    const record = presetCounts as Readonly<Record<string, number>>;
    const value = record[presetId];
    return typeof value === "number" ? value : null;
  }

  $effect(() => {
    if (lastView !== view) {
      lastView = view;
      formOpen = false;
      nameDraft = "";
      editingPresetId = null;
      editNameDraft = "";
      editOverwriteFilters = false;
      formError = "";
    }
  });

  $effect(() => {
    if (editingPresetId && !editingPreset) {
      editingPresetId = null;
      editNameDraft = "";
      editOverwriteFilters = false;
    }
  });

  $effect(() => {
    if (lastBlockedReason && !saveBlockedReason && formError === lastBlockedReason) {
      formError = "";
    }
    lastBlockedReason = saveBlockedReason;
  });

  async function openSaveForm() {
    editingPresetId = null;
    editNameDraft = "";
    editOverwriteFilters = false;
    if (saveBlockedReason) {
      formOpen = false;
      formError = saveBlockedReason;
      return;
    }
    formOpen = true;
    formError = "";
    await tick();
    nameInputEl?.focus();
  }

  function closeSaveForm() {
    formOpen = false;
    nameDraft = "";
    formError = "";
  }

  async function openEditForm(preset: SavedFilterPreset) {
    formOpen = false;
    nameDraft = "";
    editingPresetId = preset.id;
    editNameDraft = preset.name;
    editOverwriteFilters = false;
    formError = "";
    await tick();
    editNameInputEl?.focus();
    editNameInputEl?.select();
  }

  function closeEditForm() {
    editingPresetId = null;
    editNameDraft = "";
    editOverwriteFilters = false;
    formError = "";
  }

  const handleSaveEnhance: SubmitFunction = (input) => {
    formError = "";
    if (saveBlockedReason) {
      input.cancel();
      formError = saveBlockedReason;
      return;
    }
    const check = validateNewFilterPreset({
      name: nameDraft,
      view,
      filters: currentFilters,
      existing: allPresets,
    });
    if (!check.ok) {
      input.cancel();
      formError = check.error;
      void tick().then(() => nameInputEl?.focus());
      return;
    }
    input.formData.set("name", check.name);
    input.formData.set("filters", JSON.stringify(check.filters));
    const inner = setPending("filter-preset-save")(input);
    return async (result) => {
      if (typeof inner === "function") {
        await inner(result);
      }
      if (result.result.type === "success") {
        nameDraft = "";
        formError = "";
        formOpen = false;
      } else if (result.result.type === "failure") {
        const data = result.result.data as
          | { filterPresetFormError?: string; message?: string }
          | undefined;
        formError =
          data?.filterPresetFormError ??
          data?.message ??
          "Could not save this view.";
        void tick().then(() => nameInputEl?.focus());
      }
    };
  };

  function handleUpdateEnhance(preset: SavedFilterPreset): SubmitFunction {
    return (input) => {
      formError = "";
      if (editOverwriteFilters && saveBlockedReason) {
        input.cancel();
        formError = saveBlockedReason;
        return;
      }
      const nextFilters = editOverwriteFilters ? currentFilters : preset.filters;
      const check = validateUpdatedFilterPreset({
        id: preset.id,
        name: editNameDraft,
        view,
        filters: nextFilters,
        existing: allPresets,
      });
      if (!check.ok) {
        input.cancel();
        formError = check.error;
        void tick().then(() => editNameInputEl?.focus());
        return;
      }
      input.formData.set("name", check.name);
      input.formData.set("filters", JSON.stringify(check.filters));
      const inner = setPending(`filter-preset-update-${preset.id}`)(input);
      return async (result) => {
        if (typeof inner === "function") {
          await inner(result);
        }
        if (result.result.type === "success") {
          editingPresetId = null;
          editNameDraft = "";
          editOverwriteFilters = false;
          formError = "";
        } else if (result.result.type === "failure") {
          const data = result.result.data as
            | { filterPresetFormError?: string; message?: string }
            | undefined;
          formError =
            data?.filterPresetFormError ??
            data?.message ??
            "Could not update this view.";
          void tick().then(() => editNameInputEl?.focus());
        }
      };
    };
  }

  function handleDeleteEnhance(preset: SavedFilterPreset): SubmitFunction {
    return (input) => {
      const inner = setPending(`filter-preset-delete-${preset.id}`)(input);
      return async (result) => {
        if (typeof inner === "function") {
          await inner(result);
        }
        if (
          result.result.type === "success" &&
          editingPresetId === preset.id
        ) {
          closeEditForm();
        }
      };
    };
  }
</script>

<section
  aria-label="Saved views"
  data-saved-views-bar
  class="mb-6 rounded-container bg-surface-50-950/60 p-4"
>
  <div class="flex min-w-0 flex-wrap items-center justify-between gap-3">
    <div class="flex min-w-0 flex-wrap items-center gap-2">
      <span class="mr-1 text-xs font-medium text-surface-700-300">
        Saved views:
      </span>
      {#if viewPresets.length > 0}
        {#each viewPresets as preset (preset.id)}
          {const active = $derived(doesPresetMatchCurrentFilters(preset, currentFilters, {
            fallbackSourceId,
          }))}
          {const matchCount = $derived(countForPreset(preset.id))}
          {const isEditing = $derived(editingPresetId === preset.id)}
          <div
            data-saved-view-item={preset.id}
            class={`inline-flex max-w-full items-center rounded-full transition-colors ${
              active || isEditing
                ? "preset-tonal-primary ring-1 ring-primary-500/40"
                : "border border-surface-300-700/70 bg-surface-50-950/60 text-surface-800-200"
            }`}
          >
            <button
              type="button"
              data-saved-view-chip={preset.id}
              aria-pressed={active ? "true" : "false"}
              class="focus-ring inline-flex min-h-11 max-w-full items-center gap-1.5 rounded-l-full pl-3.5 pr-1.5 text-xs font-medium transition-opacity hover:opacity-85"
              onclick={() => onApply(preset)}
            >
              <span class="text-reflow truncate">{preset.name}</span>
              {#if matchCount !== null}
                <span
                  data-saved-view-count={preset.id}
                  class="rounded-full bg-surface-200-800/80 px-1.5 py-0.5 text-xs font-semibold tabular-nums text-surface-800-200"
                >
                  {matchCount}
                </span>
              {/if}
            </button>
            <button
              type="button"
              data-edit-saved-view={preset.id}
              aria-label={`Edit saved view ${preset.name}`}
              aria-expanded={isEditing ? "true" : "false"}
              disabled={isPending(`filter-preset-update-${preset.id}`) || isPending(`filter-preset-delete-${preset.id}`)}
              class="focus-ring inline-flex min-h-11 min-w-9 items-center justify-center text-current opacity-75 transition-opacity hover:opacity-100 disabled:opacity-40"
              onclick={() => (isEditing ? closeEditForm() : openEditForm(preset))}
            >
              <Pencil size={13} aria-hidden="true" />
            </button>
            <form
              method="POST"
              action="?/deleteFilterPreset"
              {@attach enhance(handleDeleteEnhance(preset))}
              class="inline-flex shrink-0"
            >
              <ProfileField {profileId} {view} />
              <input type="hidden" name="id" value={preset.id} />
              <button
                type="submit"
                data-delete-saved-view={preset.id}
                aria-label={`Delete saved view ${preset.name}`}
                disabled={isPending(`filter-preset-delete-${preset.id}`)}
                class="focus-ring inline-flex min-h-11 min-w-11 items-center justify-center rounded-r-full text-current opacity-75 transition-opacity hover:opacity-100 disabled:opacity-40"
              >
                <X size={14} aria-hidden="true" />
              </button>
            </form>
          </div>
        {/each}
      {:else if !formOpen}
        <span class="text-xs text-surface-700-300">
          None yet — save your current filters for one-click access.
        </span>
      {/if}
    </div>

    {#if editingPreset}
      <form
        method="POST"
        action="?/updateFilterPreset"
        {@attach enhance(handleUpdateEnhance(editingPreset))}
        data-edit-saved-view-form={editingPreset.id}
        class="flex w-full min-w-0 flex-wrap items-center gap-2 sm:ml-auto sm:w-auto"
      >
        <ProfileField {profileId} {view} />
        <input type="hidden" name="id" value={editingPreset.id} />
        <input type="hidden" name="filters" value={serializedEditFilters} />
        <input
          bind:this={editNameInputEl}
          type="text"
          name="name"
          maxlength={MAX_FILTER_PRESET_NAME_LENGTH}
          aria-label="Rename saved view"
          aria-invalid={formError ? "true" : undefined}
          placeholder="Rename this view…"
          data-edit-view-name-input
          bind:value={editNameDraft}
          oninput={() => {
            if (formError) formError = "";
          }}
          class="input min-h-11 w-full min-w-0 flex-1 bg-surface-50-950 px-3 text-sm sm:w-48 sm:flex-none"
        />
        <label class="inline-flex min-h-11 cursor-pointer items-center gap-1.5 text-xs text-surface-700-300">
          <input
            type="checkbox"
            data-edit-view-update-filters
            class="checkbox"
            disabled={Boolean(saveBlockedReason)}
            bind:checked={editOverwriteFilters}
          />
          <span>Update filters to current</span>
        </label>
        <button
          type="submit"
          data-edit-view-submit
          disabled={isPending(`filter-preset-update-${editingPreset.id}`)}
          class="btn btn-sm btn-reflow min-h-11 shrink-0 preset-filled-primary-500"
        >
          Save
        </button>
        <button
          type="button"
          data-edit-view-cancel
          class="btn btn-sm btn-reflow min-h-11 shrink-0 preset-tonal-surface"
          onclick={closeEditForm}
        >
          Cancel
        </button>
      </form>
    {:else if formOpen}
      <form
        method="POST"
        action="?/saveFilterPreset"
        {@attach enhance(handleSaveEnhance)}
        class="flex w-full min-w-0 flex-wrap items-center gap-2 sm:ml-auto sm:w-auto"
      >
        <ProfileField {profileId} {view} />
        <input type="hidden" name="filters" value={serializedFilters} />
        <input
          bind:this={nameInputEl}
          type="text"
          name="name"
          maxlength={MAX_FILTER_PRESET_NAME_LENGTH}
          aria-label="Name this view"
          aria-invalid={formError ? "true" : undefined}
          placeholder="Name this view…"
          data-save-view-name-input
          bind:value={nameDraft}
          oninput={() => {
            if (formError) formError = "";
          }}
          class="input min-h-11 w-full min-w-0 flex-1 bg-surface-50-950 px-3 text-sm sm:w-48 sm:flex-none"
        />
        <button
          type="submit"
          data-save-view-submit
          disabled={isPending("filter-preset-save")}
          class="btn btn-sm btn-reflow min-h-11 shrink-0 preset-filled-primary-500"
        >
          Save
        </button>
        <button
          type="button"
          data-save-view-cancel
          class="btn btn-sm btn-reflow min-h-11 shrink-0 preset-tonal-surface"
          onclick={closeSaveForm}
        >
          Cancel
        </button>
      </form>
    {:else}
      <button
        type="button"
        data-open-save-view-btn
        class="btn btn-sm btn-reflow min-h-11 shrink-0 preset-outlined-surface sm:ml-auto"
        onclick={openSaveForm}
      >
        <BookmarkPlus size={15} aria-hidden="true" /> Save view
      </button>
    {/if}
  </div>

  {#if formError}
    <p
      role="alert"
      data-saved-view-error
      class="mt-2 text-xs font-medium text-error-700-300"
    >
      {formError}
    </p>
  {/if}
</section>
