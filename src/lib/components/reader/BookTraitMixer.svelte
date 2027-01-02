<script lang="ts">
  import { ChevronDown, ChevronUp, SlidersHorizontal } from "@lucide/svelte";
  import ChipToggle from "#lib/components/ChipToggle.svelte";
  import {
    countSelectedTraits,
    createEmptyTraitMixerSelection,
    extractBookTraits,
    formatTraitMoodLabel,
    formatTraitPaceLabel,
    toggleGenreSelection,
    toggleMoodSelection,
    toggleSingleTrait,
    type BookTraitSource,
    type TraitMixerSelection,
  } from "#lib/book-trait-mixer.js";

  let {
    bookId,
    book,
    targetView,
    onApply,
  }: {
    bookId: number;
    book: BookTraitSource;
    targetView: "discover" | "saved";
    onApply: (selection: TraitMixerSelection) => void;
  } = $props();

  const traits = $derived(extractBookTraits(book));
  let expanded = $state(false);
  let selection = $state<TraitMixerSelection>(createEmptyTraitMixerSelection());

  $effect(() => {
    void bookId;
    expanded = false;
    selection = createEmptyTraitMixerSelection();
  });

  const panelId = $derived(`book-trait-mixer-panel-${bookId}`);
  const selectedCount = $derived(countSelectedTraits(selection));
  const targetLabel = $derived(targetView === "saved" ? "Shortlist" : "Discover");
  const applyLabel = $derived(
    selectedCount > 0
      ? `Apply ${selectedCount} ${selectedCount === 1 ? "filter" : "filters"} to ${targetLabel}`
      : `Apply to ${targetLabel}`,
  );

  function handleApply() {
    if (selectedCount === 0) return;
    onApply({
      genres: [...selection.genres],
      moods: [...selection.moods],
      pace: selection.pace,
      settingPlace: selection.settingPlace,
      settingPeriod: selection.settingPeriod,
      era: selection.era ? { ...selection.era } : null,
      length: selection.length,
      originalLanguage: selection.originalLanguage,
      excludeAuthor: selection.excludeAuthor,
    });
  }
</script>

{#if traits.hasEnoughTraits}
  <section
    data-book-trait-mixer={bookId}
    aria-label="Find more with these elements"
    class="rounded-container border border-surface-300-700/60 bg-surface-100-900/50"
  >
    <button
      type="button"
      data-trait-mixer-toggle
      aria-expanded={expanded}
      aria-controls={panelId}
      class="focus-ring flex min-h-11 w-full cursor-pointer items-center justify-between gap-3 rounded-container px-4 py-2.5 text-left text-sm font-medium text-surface-950-50 transition-colors hover:bg-surface-200-800/40"
      onclick={() => {
        expanded = !expanded;
      }}
    >
      <span class="inline-flex min-w-0 items-center gap-2">
        <SlidersHorizontal size={15} class="shrink-0 text-primary-600-400" aria-hidden="true" />
        <span class="text-reflow">Find more with these elements</span>
      </span>
      {#if expanded}
        <ChevronUp size={16} class="shrink-0 text-surface-700-300" aria-hidden="true" />
      {:else}
        <ChevronDown size={16} class="shrink-0 text-surface-700-300" aria-hidden="true" />
      {/if}
    </button>

    {#if expanded}
      <div
        id={panelId}
        data-trait-mixer-panel
        class="flex flex-col gap-3.5 border-t border-surface-300-700/50 px-4 py-3.5"
      >
        <p class="text-xs text-surface-700-300">
          Pick any combination of traits from this book to filter {targetLabel}.
        </p>

        {#if traits.genres.length > 0}
          <div role="group" aria-label="Genres" data-trait-chip-group="genres" class="flex flex-col gap-1.5">
            <span class="text-xs font-medium text-surface-700-300">Genres</span>
            <div class="flex flex-wrap items-center gap-1.5">
              {#each traits.genres as genre (genre)}
                <ChipToggle
                  bind:pressed={
                    () =>
                      selection.genres.some(
                        (item) => item.trim().toLowerCase() === genre.trim().toLowerCase(),
                      ),
                    () => {
                      selection = {
                        ...selection,
                        genres: toggleGenreSelection(selection.genres, genre),
                      };
                    }
                  }
                  label={genre}
                  ariaLabel={`Genre: ${genre}`}
                />
              {/each}
            </div>
          </div>
        {/if}

        {#if traits.moods.length > 0}
          <div role="group" aria-label="Moods" data-trait-chip-group="moods" class="flex flex-col gap-1.5">
            <span class="text-xs font-medium text-surface-700-300">Moods</span>
            <div class="flex flex-wrap items-center gap-1.5">
              {#each traits.moods as mood (mood)}
                {const moodLabel = $derived(formatTraitMoodLabel(mood))}
                <ChipToggle
                  bind:pressed={
                    () => selection.moods.includes(mood),
                    () => {
                      selection = {
                        ...selection,
                        moods: toggleMoodSelection(selection.moods, mood),
                      };
                    }
                  }
                  label={moodLabel}
                  ariaLabel={`Mood: ${moodLabel}`}
                  activeClass="preset-filled-tertiary-500"
                  inactiveClass="preset-tonal-tertiary"
                />
              {/each}
            </div>
          </div>
        {/if}

        {#if traits.pace}
          {const paceValue = $derived(traits.pace)}
          {const paceLabel = $derived(formatTraitPaceLabel(paceValue))}
          <div role="group" aria-label="Pace" data-trait-chip-group="pace" class="flex flex-col gap-1.5">
            <span class="text-xs font-medium text-surface-700-300">Pace</span>
            <div class="flex flex-wrap items-center gap-1.5">
              <ChipToggle
                bind:pressed={
                  () => selection.pace === paceValue,
                  () => {
                    selection = {
                      ...selection,
                      pace: toggleSingleTrait(selection.pace, paceValue),
                    };
                  }
                }
                label={paceLabel}
                ariaLabel={`Pace: ${paceLabel}`}
                activeClass="preset-filled-tertiary-500"
                inactiveClass="preset-tonal-tertiary"
              />
            </div>
          </div>
        {/if}

        {#if traits.settingPlaces.length > 0}
          <div role="group" aria-label="Setting place" data-trait-chip-group="setting_place" class="flex flex-col gap-1.5">
            <span class="text-xs font-medium text-surface-700-300">Setting place</span>
            <div class="flex flex-wrap items-center gap-1.5">
              {#each traits.settingPlaces as place (place)}
                <ChipToggle
                  bind:pressed={
                    () => selection.settingPlace.trim().toLowerCase() === place.toLowerCase(),
                    () => {
                      selection = {
                        ...selection,
                        settingPlace: toggleSingleTrait(selection.settingPlace, place),
                      };
                    }
                  }
                  label={place}
                  ariaLabel={`Setting place: ${place}`}
                />
              {/each}
            </div>
          </div>
        {/if}

        {#if traits.settingPeriods.length > 0}
          <div role="group" aria-label="Setting period" data-trait-chip-group="setting_period" class="flex flex-col gap-1.5">
            <span class="text-xs font-medium text-surface-700-300">Setting period</span>
            <div class="flex flex-wrap items-center gap-1.5">
              {#each traits.settingPeriods as period (period)}
                <ChipToggle
                  bind:pressed={
                    () => selection.settingPeriod.trim().toLowerCase() === period.toLowerCase(),
                    () => {
                      selection = {
                        ...selection,
                        settingPeriod: toggleSingleTrait(selection.settingPeriod, period),
                      };
                    }
                  }
                  label={period}
                  ariaLabel={`Setting period: ${period}`}
                  activeClass="preset-filled-tertiary-500"
                  inactiveClass="preset-tonal-tertiary"
                />
              {/each}
            </div>
          </div>
        {/if}

        {#if traits.era}
          {const eraTrait = $derived(traits.era)}
          <div role="group" aria-label="Publication era" data-trait-chip-group="era" class="flex flex-col gap-1.5">
            <span class="text-xs font-medium text-surface-700-300">Publication era</span>
            <div class="flex flex-wrap items-center gap-1.5">
              <ChipToggle
                bind:pressed={
                  () =>
                    selection.era?.start === eraTrait.start &&
                    selection.era?.end === eraTrait.end,
                  () => {
                    const isCurrent =
                      selection.era?.start === eraTrait.start &&
                      selection.era?.end === eraTrait.end;
                    selection = {
                      ...selection,
                      era: isCurrent ? null : { ...eraTrait },
                    };
                  }
                }
                label={eraTrait.label}
                ariaLabel={`Publication era: ${eraTrait.label}`}
              />
            </div>
          </div>
        {/if}

        {#if traits.length}
          {const lengthTrait = $derived(traits.length)}
          <div role="group" aria-label="Length" data-trait-chip-group="length" class="flex flex-col gap-1.5">
            <span class="text-xs font-medium text-surface-700-300">Length</span>
            <div class="flex flex-wrap items-center gap-1.5">
              <ChipToggle
                bind:pressed={
                  () => selection.length === lengthTrait.bucket,
                  () => {
                    selection = {
                      ...selection,
                      length: toggleSingleTrait(selection.length, lengthTrait.bucket),
                    };
                  }
                }
                label={lengthTrait.label}
                ariaLabel={`Length: ${lengthTrait.label}`}
              />
            </div>
          </div>
        {/if}

        {#if traits.originalLanguage}
          {const languageValue = $derived(traits.originalLanguage)}
          <div role="group" aria-label="Original language" data-trait-chip-group="original_language" class="flex flex-col gap-1.5">
            <span class="text-xs font-medium text-surface-700-300">Original language</span>
            <div class="flex flex-wrap items-center gap-1.5">
              <ChipToggle
                bind:pressed={
                  () =>
                    selection.originalLanguage.trim().toLowerCase() ===
                    languageValue.toLowerCase(),
                  () => {
                    selection = {
                      ...selection,
                      originalLanguage: toggleSingleTrait(
                        selection.originalLanguage,
                        languageValue,
                      ),
                    };
                  }
                }
                label={languageValue}
                ariaLabel={`Original language: ${languageValue}`}
              />
            </div>
          </div>
        {/if}

        {#if traits.author}
          <label class="inline-flex min-h-10 cursor-pointer items-center gap-2 text-xs font-medium text-surface-800-200">
            <input
              type="checkbox"
              data-trait-mixer-exclude-author
              class="checkbox focus-ring"
              checked={selection.excludeAuthor}
              onchange={(event) => {
                selection = {
                  ...selection,
                  excludeAuthor: (event.currentTarget as HTMLInputElement).checked,
                };
              }}
            />
            <span class="text-reflow">Exclude this author ({traits.author})</span>
          </label>
        {/if}

        <div class="flex flex-wrap items-center justify-between gap-2 border-t border-surface-300-700/40 pt-3">
          <button
            type="button"
            data-trait-mixer-apply
            disabled={selectedCount === 0}
            class="btn btn-sm btn-reflow focus-ring min-h-10 preset-filled-primary-500 disabled:cursor-not-allowed disabled:opacity-50"
            onclick={handleApply}
          >
            {applyLabel}
          </button>
          {#if selectedCount > 0}
            <button
              type="button"
              data-trait-mixer-clear
              class="focus-ring inline-flex min-h-10 items-center px-2 text-xs font-medium text-surface-700-300 underline decoration-surface-500/50 underline-offset-4 hover:text-surface-950-50"
              onclick={() => {
                selection = createEmptyTraitMixerSelection();
              }}
            >
              Clear selection
            </button>
          {/if}
        </div>
      </div>
    {/if}
  </section>
{/if}
