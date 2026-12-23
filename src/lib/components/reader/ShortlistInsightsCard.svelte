<script lang="ts">
  import { ChevronDown } from "@lucide/svelte";
  import { formatListeningHours } from "../../audio-duration.js";
  import type { BookFormat, BookFormatFilter } from "../../book-format.js";
  import type { BookMood, BookPace, BookPaceFilter } from "../../mood-pace.js";
  import type { BookLengthBucket } from "../../page-state.js";
  import {
    AUDIO_PLAYBACK_SPEED_PRESETS,
    DEFAULT_READING_SPEED_PREFERENCES,
    MAX_PAGES_PER_HOUR,
    MIN_PAGES_PER_HOUR,
    formatPlaybackSpeed,
    normalizePagesPerHour,
    normalizeReadingSpeedPreferences,
    type ReadingSpeedPreferences,
    type ShortlistTimeBudgetFilter,
    type ShortlistTimeBudgetKey,
  } from "../../reading-time.js";
  import type {
    ShortlistAgeBucketFilter,
    ShortlistAgeBucketKey,
    ShortlistInsightsSummary,
  } from "../../shortlist-insights.js";

  interface Props {
    summary: ShortlistInsightsSummary;
    savedOwnedOnly: boolean;
    savedBookFormat: BookFormatFilter;
    savedLength: BookLengthBucket;
    savedGenre: string;
    savedMoods: readonly BookMood[];
    savedPace: BookPaceFilter;
    savedAgeBucket: ShortlistAgeBucketFilter;
    savedTimeBudget?: ShortlistTimeBudgetFilter;
    speedPreferences?: ReadingSpeedPreferences;
    hasActiveFilters: boolean;
    onToggleOwnedOnly: () => void;
    onToggleFormat: (format: BookFormat) => void;
    onToggleLength: (length: Exclude<BookLengthBucket, "">) => void;
    onToggleGenre: (genre: string) => void;
    onTogglePace: (pace: BookPace) => void;
    onToggleMood: (mood: BookMood) => void;
    onToggleAgeBucket: (bucket: ShortlistAgeBucketKey) => void;
    onToggleTimeBudget?: (bucket: ShortlistTimeBudgetKey) => void;
    onChangeSpeedPreferences?: (next: ReadingSpeedPreferences) => void;
    onClearFilters: () => void;
  }

  let {
    summary,
    savedOwnedOnly,
    savedBookFormat,
    savedLength,
    savedGenre,
    savedMoods,
    savedPace,
    savedAgeBucket,
    savedTimeBudget = "",
    speedPreferences = DEFAULT_READING_SPEED_PREFERENCES,
    hasActiveFilters,
    onToggleOwnedOnly,
    onToggleFormat,
    onToggleLength,
    onToggleGenre,
    onTogglePace,
    onToggleMood,
    onToggleAgeBucket,
    onToggleTimeBudget = undefined,
    onChangeSpeedPreferences = undefined,
    onClearFilters,
  }: Props = $props();

  let open = $state(false);

  const controlIdPrefix = $props.id();
  const pagesInputId = $derived(`${controlIdPrefix}-shortlist-pages-per-hour`);
  const audioSelectId = $derived(`${controlIdPrefix}-shortlist-audio-speed`);

  const normalizedSpeed = $derived(
    normalizeReadingSpeedPreferences(speedPreferences),
  );

  const audioSpeedOptions = $derived.by(() => {
    const speeds = new Set<number>(AUDIO_PLAYBACK_SPEED_PRESETS);
    speeds.add(normalizedSpeed.audioPlaybackSpeed);
    return [...speeds].sort((a, b) => a - b);
  });

  const visibleTimeBudgetBuckets = $derived(
    summary.timeBudgetBuckets.filter(
      (bucket) =>
        bucket.key !== "unknown" ||
        bucket.count > 0 ||
        savedTimeBudget === "unknown",
    ),
  );

  const rawAudioHours = $derived(
    formatListeningHours(summary.totalAudioMinutes),
  );
  const adjustedAudioHours = $derived(
    formatListeningHours(summary.adjustedAudioMinutes),
  );

  function commitSpeed(patch: Partial<ReadingSpeedPreferences>) {
    if (!onChangeSpeedPreferences) return;
    onChangeSpeedPreferences(
      normalizeReadingSpeedPreferences({
        ...normalizedSpeed,
        ...patch,
      }),
    );
  }

  function handlePagesInput(event: Event) {
    const target = event.currentTarget as HTMLInputElement;
    const raw = target.value.trim();
    if (!raw) return;
    const parsed = Number(raw);
    if (
      Number.isFinite(parsed) &&
      parsed >= MIN_PAGES_PER_HOUR &&
      parsed <= MAX_PAGES_PER_HOUR
    ) {
      commitSpeed({ pagesPerHour: parsed });
    }
  }

  function handlePagesCommit(event: Event) {
    const target = event.currentTarget as HTMLInputElement;
    const next = target.value.trim()
      ? normalizePagesPerHour(target.value)
      : normalizedSpeed.pagesPerHour;
    commitSpeed({ pagesPerHour: next });
    target.value = String(next);
  }

  function handleAudioSpeedChange(event: Event) {
    const target = event.currentTarget as HTMLSelectElement;
    commitSpeed({ audioPlaybackSpeed: Number(target.value) });
  }

  const normalizedSavedGenre = $derived(savedGenre.trim().toLowerCase());

  const visibleAgeBuckets = $derived(
    summary.ageBuckets.filter(
      (bucket) =>
        bucket.key !== "unknown" ||
        bucket.count > 0 ||
        savedAgeBucket === "unknown",
    ),
  );

  const filterableFormatBuckets = $derived(
    summary.formatBuckets.filter(
      (bucket): bucket is typeof bucket & { key: BookFormat } =>
        bucket.key !== "unspecified",
    ),
  );

  const unspecifiedFormatCount = $derived(
    summary.formatBuckets.find((bucket) => bucket.key === "unspecified")
      ?.count ?? 0,
  );

  const filterableLengthBuckets = $derived(
    summary.lengthBuckets.filter(
      (
        bucket,
      ): bucket is typeof bucket & { key: Exclude<BookLengthBucket, ""> } =>
        bucket.key !== "unknown",
    ),
  );

  const unknownLengthCount = $derived(
    summary.lengthBuckets.find((bucket) => bucket.key === "unknown")?.count ?? 0,
  );

  const headerStatsText = $derived.by(() => {
    const savedLabel = `${summary.totalBooks.toLocaleString("en-US")} saved`;
    const ownedLabel = `${summary.ownedCount.toLocaleString("en-US")} owned (${summary.ownedPercentage}%)`;
    const staleLabel = `${summary.staleCount.toLocaleString("en-US")} waiting 6+ mo`;
    return `${savedLabel} · ${ownedLabel} · ${staleLabel}`;
  });
</script>

<section
  aria-labelledby="shortlist-insights-heading"
  class="card mb-5 min-w-0 preset-tonal-surface p-4 sm:p-5"
  data-shortlist-insights
>
  <div class="flex flex-wrap items-center justify-between gap-3">
    <div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1.5">
      <p
        id="shortlist-insights-heading"
        class="text-base font-semibold text-surface-950-50"
      >
        Shortlist insights
      </p>
      <p
        class="text-reflow text-xs text-surface-700-300 tabular-nums"
        data-shortlist-insights-summary
      >
        {headerStatsText}
      </p>
      {#if !open}
        <button
          type="button"
          data-shortlist-insight-owned
          aria-pressed={savedOwnedOnly}
          class={`btn btn-xs btn-reflow min-h-9 rounded-full border tabular-nums ${
            savedOwnedOnly
              ? "border-primary-500/70 preset-filled-primary-500"
              : "border-surface-300-700/60 preset-tonal-surface"
          }`}
          onclick={onToggleOwnedOnly}
        >
          Owned unread · {summary.ownedCount.toLocaleString("en-US")}
        </button>
      {/if}
    </div>
    <div class="flex flex-wrap items-center gap-2">
      {#if hasActiveFilters}
        <button
          type="button"
          data-shortlist-insights-clear-filters
          class="btn btn-xs btn-reflow min-h-10 text-primary-600-400 underline-offset-2 hover:underline"
          onclick={onClearFilters}
        >
          Clear filters
        </button>
      {/if}
      <button
        type="button"
        id="shortlist-insights-toggle"
        data-shortlist-insights-toggle
        class="btn btn-sm btn-reflow min-h-10 shrink-0 preset-tonal-surface"
        aria-expanded={open}
        aria-controls="shortlist-insights-body"
        onclick={() => (open = !open)}
      >
        <span>{open ? "Hide insights" : "Show insights"}</span>
        <ChevronDown
          size={15}
          aria-hidden="true"
          class={open ? "rotate-180 transition-transform" : "transition-transform"}
        />
      </button>
    </div>
  </div>

  {#if open}
    <div
      id="shortlist-insights-body"
      data-shortlist-insights-body
      class="mt-4 grid grid-cols-1 gap-5 border-t border-surface-300-700/40 pt-4 md:grid-cols-2 xl:grid-cols-3"
    >
      <div
        class="min-w-0"
        role="group"
        aria-labelledby="shortlist-insights-age-label"
      >
        <p
          id="shortlist-insights-age-label"
          class="mb-2 flex min-h-8 items-center text-sm font-semibold text-surface-950-50"
        >
          Saved age
        </p>
        <div class="flex flex-wrap gap-1.5">
          {#each visibleAgeBuckets as bucket (bucket.key)}
            {@const active = savedAgeBucket === bucket.key}
            <button
              type="button"
              aria-pressed={active}
              data-shortlist-insight-age={bucket.key}
              class={`btn btn-xs btn-reflow min-h-9 rounded-full border tabular-nums ${
                active
                  ? "border-primary-500/70 preset-filled-primary-500"
                  : "border-surface-300-700/60 preset-tonal-surface"
              }`}
              onclick={() => onToggleAgeBucket(bucket.key)}
            >
              <span>{bucket.label}</span>
              <span class="opacity-80">{bucket.count}</span>
            </button>
          {/each}
        </div>
      </div>

      <div
        class="min-w-0"
        role="group"
        aria-labelledby="shortlist-insights-ownership-format-label"
      >
        <p
          id="shortlist-insights-ownership-format-label"
          class="mb-2 flex min-h-8 items-center text-sm font-semibold text-surface-950-50"
        >
          Ownership &amp; format
        </p>
        <div class="flex flex-wrap gap-1.5">
          <button
            type="button"
            aria-pressed={savedOwnedOnly}
            data-shortlist-insight-owned
            class={`btn btn-xs btn-reflow min-h-9 rounded-full border tabular-nums ${
              savedOwnedOnly
                ? "border-primary-500/70 preset-filled-primary-500"
                : "border-surface-300-700/60 preset-tonal-surface"
            }`}
            onclick={onToggleOwnedOnly}
          >
            <span>Owned unread</span>
            <span class="opacity-80">{summary.ownedCount} ({summary.ownedPercentage}%)</span>
          </button>
          {#each filterableFormatBuckets as bucket (bucket.key)}
            {@const active = savedBookFormat === bucket.key}
            <button
              type="button"
              aria-pressed={active}
              data-shortlist-insight-format={bucket.key}
              class={`btn btn-xs btn-reflow min-h-9 rounded-full border tabular-nums ${
                active
                  ? "border-primary-500/70 preset-filled-primary-500"
                  : "border-surface-300-700/60 preset-tonal-surface"
              }`}
              onclick={() => onToggleFormat(bucket.key)}
            >
              <span>{bucket.label}</span>
              <span class="opacity-80">{bucket.count}</span>
            </button>
          {/each}
          {#if unspecifiedFormatCount > 0}
            <span
              data-shortlist-insight-format-unspecified
              class="inline-flex min-h-9 items-center gap-1 rounded-full border border-dashed border-surface-300-700/60 px-2.5 py-1 text-xs text-surface-700-300 tabular-nums"
            >
              <span>Unspecified</span>
              <span>{unspecifiedFormatCount}</span>
            </span>
          {/if}
        </div>
      </div>

      <div
        class="min-w-0"
        role="group"
        aria-labelledby="shortlist-insights-length-label"
      >
        <p
          id="shortlist-insights-length-label"
          class="mb-2 flex min-h-8 items-center text-sm font-semibold text-surface-950-50"
        >
          Book length
        </p>
        <div class="flex flex-wrap gap-1.5">
          {#each filterableLengthBuckets as bucket (bucket.key)}
            {@const active = savedLength === bucket.key}
            <button
              type="button"
              aria-pressed={active}
              data-shortlist-insight-length={bucket.key}
              class={`btn btn-xs btn-reflow min-h-9 rounded-full border tabular-nums ${
                active
                  ? "border-primary-500/70 preset-filled-primary-500"
                  : "border-surface-300-700/60 preset-tonal-surface"
              }`}
              onclick={() => onToggleLength(bucket.key)}
            >
              <span>{bucket.label}</span>
              <span class="opacity-80">{bucket.count}</span>
            </button>
          {/each}
          {#if unknownLengthCount > 0}
            <span
              data-shortlist-insight-length-unknown
              class="inline-flex min-h-9 items-center gap-1 rounded-full border border-dashed border-surface-300-700/60 px-2.5 py-1 text-xs text-surface-700-300 tabular-nums"
            >
              <span>Unknown</span>
              <span>{unknownLengthCount}</span>
            </span>
          {/if}
        </div>
      </div>

      <div
        class="min-w-0"
        role="group"
        aria-labelledby="shortlist-insights-time-label"
        data-shortlist-time-budget-section
      >
        <p
          id="shortlist-insights-time-label"
          class="mb-2 flex min-h-8 items-center text-sm font-semibold text-surface-950-50"
        >
          Estimated finish time
        </p>
        <div
          data-shortlist-speed-controls
          class="mb-2.5 flex flex-wrap items-center gap-x-3 gap-y-2 text-xs"
        >
          <div class="flex items-center gap-1.5">
            <label for={pagesInputId} class="text-surface-700-300">Reading</label>
            <input
              id={pagesInputId}
              data-shortlist-pages-per-hour
              type="number"
              inputmode="numeric"
              min={MIN_PAGES_PER_HOUR}
              max={MAX_PAGES_PER_HOUR}
              step="1"
              value={normalizedSpeed.pagesPerHour}
              oninput={handlePagesInput}
              onchange={handlePagesCommit}
              onblur={handlePagesCommit}
              class="input min-h-9 w-20 px-2 py-1 text-xs tabular-nums preset-filled-surface-50-950"
            />
            <span class="text-surface-600-400">p/hr</span>
          </div>
          <div class="flex items-center gap-1.5">
            <label for={audioSelectId} class="text-surface-700-300">Audio</label>
            <select
              id={audioSelectId}
              data-shortlist-audio-speed
              value={String(normalizedSpeed.audioPlaybackSpeed)}
              onchange={handleAudioSpeedChange}
              class="select min-h-9 w-24 px-2 py-1 text-xs tabular-nums preset-filled-surface-50-950"
            >
              {#each audioSpeedOptions as speed (speed)}
                <option value={String(speed)}>{formatPlaybackSpeed(speed)}</option>
              {/each}
            </select>
          </div>
        </div>
        {#if summary.booksWithAudioDuration > 0}
          <p
            data-shortlist-audio-totals
            class="mb-2 text-xs text-surface-700-300 tabular-nums"
          >
            Audio total: {rawAudioHours}h at 1x{#if normalizedSpeed.audioPlaybackSpeed !== 1}{" · "}<span class="font-medium text-surface-950-50">{adjustedAudioHours}h at {formatPlaybackSpeed(normalizedSpeed.audioPlaybackSpeed)}</span>{/if}
            ({summary.booksWithAudioDuration} {summary.booksWithAudioDuration === 1 ? "book" : "books"})
          </p>
        {/if}
        <div class="flex flex-wrap gap-1.5">
          {#each visibleTimeBudgetBuckets as bucket (bucket.key)}
            {@const active = savedTimeBudget === bucket.key}
            <button
              type="button"
              aria-pressed={active}
              data-shortlist-insight-time-budget={bucket.key}
              class={`btn btn-xs btn-reflow min-h-9 rounded-full border tabular-nums ${
                active
                  ? "border-primary-500/70 preset-filled-primary-500"
                  : "border-surface-300-700/60 preset-tonal-surface"
              }`}
              onclick={() => onToggleTimeBudget?.(bucket.key)}
            >
              <span>{bucket.label}</span>
              <span class="opacity-80">{bucket.count}</span>
            </button>
          {/each}
        </div>
      </div>

      <div
        class="min-w-0"
        role="group"
        aria-labelledby="shortlist-insights-genres-label"
      >
        <p
          id="shortlist-insights-genres-label"
          class="mb-2 flex min-h-8 items-center text-sm font-semibold text-surface-950-50"
        >
          Top genres
        </p>
        {#if summary.topGenres.length > 0}
          <div class="flex flex-wrap gap-1.5">
            {#each summary.topGenres as genre (genre.key)}
              {@const active = normalizedSavedGenre === genre.key}
              <button
                type="button"
                aria-pressed={active}
                data-shortlist-insight-genre={genre.key}
                class={`btn btn-xs btn-reflow min-h-9 rounded-full border tabular-nums ${
                  active
                    ? "border-primary-500/70 preset-filled-primary-500"
                    : "border-surface-300-700/60 preset-tonal-surface"
                }`}
                onclick={() => onToggleGenre(genre.name)}
              >
                <span>{genre.name}</span>
                <span class="opacity-80">{genre.count}</span>
              </button>
            {/each}
          </div>
        {:else}
          <p class="text-xs text-surface-600-400">No genres tagged yet.</p>
        {/if}
      </div>

      <div
        class="min-w-0"
        role="group"
        aria-labelledby="shortlist-insights-pace-label"
      >
        <p
          id="shortlist-insights-pace-label"
          class="mb-2 flex min-h-8 items-center text-sm font-semibold text-surface-950-50"
        >
          Pace
        </p>
        <div class="flex flex-wrap gap-1.5">
          {#each summary.paceBuckets as bucket (bucket.key)}
            {@const active = savedPace === bucket.key}
            <button
              type="button"
              aria-pressed={active}
              data-shortlist-insight-pace={bucket.key}
              class={`btn btn-xs btn-reflow min-h-9 rounded-full border tabular-nums ${
                active
                  ? "border-primary-500/70 preset-filled-primary-500"
                  : "border-surface-300-700/60 preset-tonal-surface"
              }`}
              onclick={() => onTogglePace(bucket.key)}
            >
              <span>{bucket.label}</span>
              <span class="opacity-80">{bucket.count}</span>
            </button>
          {/each}
        </div>
      </div>

      <div
        class="min-w-0"
        role="group"
        aria-labelledby="shortlist-insights-moods-label"
      >
        <p
          id="shortlist-insights-moods-label"
          class="mb-2 flex min-h-8 items-center text-sm font-semibold text-surface-950-50"
        >
          Moods
        </p>
        {#if summary.topMoods.length > 0}
          <div class="flex flex-wrap gap-1.5">
            {#each summary.topMoods as bucket (bucket.key)}
              {@const active = savedMoods.includes(bucket.key)}
              <button
                type="button"
                aria-pressed={active}
                data-shortlist-insight-mood={bucket.key}
                class={`btn btn-xs btn-reflow min-h-9 rounded-full border tabular-nums ${
                  active
                    ? "border-primary-500/70 preset-filled-primary-500"
                    : "border-surface-300-700/60 preset-tonal-surface"
                }`}
                onclick={() => onToggleMood(bucket.key)}
              >
                <span>{bucket.label}</span>
                <span class="opacity-80">{bucket.count}</span>
              </button>
            {/each}
          </div>
        {:else}
          <p class="text-xs text-surface-600-400">No moods tagged yet.</p>
        {/if}
      </div>
    </div>
  {/if}
</section>
