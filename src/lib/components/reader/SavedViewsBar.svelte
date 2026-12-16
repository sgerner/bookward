<script lang="ts">
  import { enhance } from "$app/forms";
  import type { SubmitFunction } from "$app/forms";
  import { BookmarkPlus, X } from "@lucide/svelte";
  import { tick } from "svelte";
  import ProfileField from "#lib/components/ProfileField.svelte";
  import {
    MAX_FILTER_PRESET_NAME_LENGTH,
    doesPresetMatchCurrentFilters,
    validateNewFilterPreset,
    type FilterPresetView,
    type SavedFilterPreset,
    type SavedFilterPresetFilters,
  } from "#lib/filter-presets.js";

  let {
    view,
    profileId,
    allPresets,
    currentFilters,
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
  let lastView = $state<FilterPresetView | null>(null);
  let lastBlockedReason = $state("");

  const viewPresets = $derived(
    allPresets.filter((preset) => preset.view === view),
  );
  const serializedFilters = $derived(JSON.stringify(currentFilters));

  $effect(() => {
    if (lastView !== view) {
      lastView = view;
      formOpen = false;
      nameDraft = "";
      formError = "";
    }
  });

  $effect(() => {
    if (lastBlockedReason && !saveBlockedReason && formError === lastBlockedReason) {
      formError = "";
    }
    lastBlockedReason = saveBlockedReason;
  });

  async function openSaveForm() {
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

  function handleDeleteEnhance(preset: SavedFilterPreset): SubmitFunction {
    return (input) => {
      const inner = setPending(`filter-preset-delete-${preset.id}`)(input);
      return async (result) => {
        if (typeof inner === "function") {
          await inner(result);
        }
      };
    };
  }
</script>

<section
  aria-label="Saved views"
  data-saved-views-bar
  class="mb-6 rounded-xl border border-surface-200-800 preset-tonal-surface px-4 py-2.5"
>
  <div class="flex min-w-0 flex-wrap items-center justify-between gap-3">
    <div class="flex min-w-0 flex-wrap items-center gap-2">
      <span class="mr-1 text-xs font-medium text-surface-700-300">
        Saved views:
      </span>
      {#if viewPresets.length > 0}
        {#each viewPresets as preset (preset.id)}
          {@const active = doesPresetMatchCurrentFilters(preset, currentFilters, {
            fallbackSourceId,
          })}
          <div
            data-saved-view-item={preset.id}
            class={`inline-flex max-w-full items-center rounded-full transition-colors ${
              active
                ? "preset-tonal-primary ring-1 ring-primary-500/40"
                : "border border-surface-300-700/70 bg-surface-50-950/60 text-surface-800-200"
            }`}
          >
            <button
              type="button"
              data-saved-view-chip={preset.id}
              aria-pressed={active ? "true" : "false"}
              class="focus-ring inline-flex min-h-11 max-w-full items-center rounded-l-full pl-3.5 pr-1.5 text-xs font-medium transition-opacity hover:opacity-85"
              onclick={() => onApply(preset)}
            >
              <span class="text-reflow truncate">{preset.name}</span>
            </button>
            <form
              method="POST"
              action="?/deleteFilterPreset"
              use:enhance={handleDeleteEnhance(preset)}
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
        <span class="text-xs text-surface-600-400">
          None yet — save your current filters for one-click access.
        </span>
      {/if}
    </div>

    {#if formOpen}
      <form
        method="POST"
        action="?/saveFilterPreset"
        use:enhance={handleSaveEnhance}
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
