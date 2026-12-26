<script lang="ts">
  import {
    ArrowLeftRight,
    Calendar,
    ChevronDown,
    ChevronLeft,
    ChevronRight,
    Download,
    Printer,
    X,
  } from "@lucide/svelte";
  import {
    formatAudioDuration,
    formatListeningHours,
  } from "#lib/audio-duration.js";
  import type { CustomListSummary } from "#lib/custom-lists.js";
  import {
    buildMonthlyCoverCalendar,
    selectDefaultCalendarMonth,
    type CalendarDayCell,
  } from "#lib/reading-calendar.js";
  import type { ReadingGoalsMap } from "#lib/reading-goals.js";
  import {
    buildWrapUpMarkdownFilename,
    collectWrapUpYears,
    compareReadingYearWrapUps,
    computeReadingYearWrapUp,
    formatReadingYearWrapUpMarkdown,
  } from "#lib/reading-year-wrap-up.js";
  import {
    buildSegmentComparisonMarkdownFilename,
    buildSegmentOptions,
    compareLibrarySegments,
    formatSegmentComparisonMarkdown,
    getDefaultSegmentPair,
    type SegmentComparisonDnfItem,
    type SegmentComparisonReadItem,
    type SegmentComparisonShortlistItem,
    type SegmentDimensionShift,
    type SegmentOption,
  } from "#lib/segment-stats-comparison.js";

  let {
    items = [],
    readingGoals = {},
    defaultYear = "",
    dnfDecisions = [],
    decisionsHasMore = false,
    shortlistBooks = [],
    shortlistCount = 0,
    shortlistLoaded = true,
    customLists = [],
    onSuccess,
  }: {
    items: readonly SegmentComparisonReadItem[];
    readingGoals?: ReadingGoalsMap;
    defaultYear?: string;
    dnfDecisions?: readonly SegmentComparisonDnfItem[];
    decisionsHasMore?: boolean;
    shortlistBooks?: readonly SegmentComparisonShortlistItem[];
    shortlistCount?: number;
    shortlistLoaded?: boolean;
    customLists?: readonly CustomListSummary[];
    onSuccess?: (message: string) => void;
  } = $props();

  let sectionOpen = $state(false);
  let activeMode = $state<"year" | "compare">("year");
  let yearTabEl = $state<HTMLButtonElement | null>(null);
  let compareTabEl = $state<HTMLButtonElement | null>(null);
  let chosenYear = $state<string | null>(null);
  let chosenMonth = $state<number | null>(null);
  let selectedDayDate = $state<string | null>(null);
  let failedCoverUrls = $state<Record<string, boolean>>({});
  let compareYearChoice = $state("");
  let chosenSegmentA = $state<string | null>(null);
  let chosenSegmentB = $state<string | null>(null);

  const segmentInput = $derived({
    readItems: items,
    shortlistBooks,
    shortlistCount,
    shortlistLoaded,
    dnfDecisions,
    decisionsHasMore,
    customLists,
  });
  const segmentOptions = $derived(buildSegmentOptions(segmentInput));
  const segmentOptionIds = $derived(
    new Set(segmentOptions.map((option) => option.id)),
  );
  const defaultSegmentPair = $derived(getDefaultSegmentPair(segmentOptions));
  const selectedSegmentA = $derived(
    chosenSegmentA && segmentOptionIds.has(chosenSegmentA)
      ? chosenSegmentA
      : defaultSegmentPair[0],
  );
  const selectedSegmentB = $derived(
    chosenSegmentB && segmentOptionIds.has(chosenSegmentB)
      ? chosenSegmentB
      : defaultSegmentPair[1],
  );
  const segmentOptionGroups = $derived.by(() => {
    const groups: {
      key: SegmentOption["group"];
      label: string;
      options: SegmentOption[];
    }[] = [
      { key: "library", label: "Library", options: [] },
      { key: "read_years", label: "Read years", options: [] },
      { key: "lists", label: "Personal lists", options: [] },
      { key: "tags", label: "Personal tags", options: [] },
    ];
    for (const option of segmentOptions) {
      const target = groups.find((group) => group.key === option.group);
      if (target) target.options.push(option);
    }
    return groups.filter((group) => group.options.length > 0);
  });
  const segmentComparison = $derived(
    activeMode === "compare"
      ? compareLibrarySegments(segmentInput, selectedSegmentA, selectedSegmentB)
      : null,
  );

  const availableYears = $derived(collectWrapUpYears(items));
  const selectedYear = $derived(
    chosenYear && availableYears.includes(chosenYear)
      ? chosenYear
      : defaultYear && availableYears.includes(defaultYear)
        ? defaultYear
        : (availableYears[0] ?? ""),
  );
  const compareYearOptions = $derived(
    availableYears.filter((yearOption) => yearOption !== selectedYear),
  );
  const effectiveCompareYear = $derived(
    compareYearChoice && compareYearOptions.includes(compareYearChoice)
      ? compareYearChoice
      : "",
  );
  const selectedGoal = $derived(
    selectedYear ? (readingGoals[selectedYear] ?? null) : null,
  );
  const wrapUp = $derived(
    selectedYear
      ? computeReadingYearWrapUp(items, selectedYear, {
          goal: selectedGoal,
          dnfDecisions,
          decisionsHasMore,
        })
      : null,
  );
  const selectedMonth = $derived(
    chosenMonth !== null && chosenMonth >= 1 && chosenMonth <= 12
      ? chosenMonth
      : selectedYear
        ? selectDefaultCalendarMonth(items, selectedYear)
        : 1,
  );
  const monthlyCalendar = $derived(
    selectedYear
      ? buildMonthlyCoverCalendar(items, selectedYear, selectedMonth)
      : null,
  );
  const selectedDayCell = $derived.by((): CalendarDayCell | null => {
    if (!monthlyCalendar || !selectedDayDate) return null;
    return (
      monthlyCalendar.cells.find(
        (cell) => cell.date === selectedDayDate && cell.books.length > 0,
      ) ?? null
    );
  });

  function selectCalendarMonth(month: number) {
    const clamped = Math.min(12, Math.max(1, Math.trunc(month)));
    chosenMonth = clamped;
    selectedDayDate = null;
  }

  function toggleCalendarDay(date: string) {
    selectedDayDate = selectedDayDate === date ? null : date;
  }

  function markCoverFailed(url: string) {
    if (!failedCoverUrls[url]) {
      failedCoverUrls = { ...failedCoverUrls, [url]: true };
    }
  }
  const baselineWrapUp = $derived(
    effectiveCompareYear
      ? computeReadingYearWrapUp(items, effectiveCompareYear, {
          goal: readingGoals[effectiveCompareYear] ?? null,
        })
      : null,
  );
  const comparison = $derived(
    wrapUp && baselineWrapUp
      ? compareReadingYearWrapUps(wrapUp, baselineWrapUp)
      : null,
  );

  function formatRating(rating: number): string {
    return Number.isInteger(rating)
      ? `${rating}.0`
      : rating.toFixed(2).replace(/0$/, "");
  }

  function formatSignedInt(value: number): string {
    if (value > 0) return `+${value.toLocaleString("en-US")}`;
    if (value < 0) return `-${Math.abs(value).toLocaleString("en-US")}`;
    return "0";
  }

  function formatSignedRating(value: number): string {
    const abs = Math.abs(value).toFixed(2);
    if (value > 0) return `+${abs}★`;
    if (value < 0) return `-${abs}★`;
    return "0.00★";
  }

  function formatSignedListeningHours(minutesDelta: number): string {
    const abs = formatListeningHours(Math.abs(minutesDelta));
    if (minutesDelta > 0) return `+${abs} hrs`;
    if (minutesDelta < 0) return `-${abs} hrs`;
    return "0 hrs";
  }

  function formatSignedPp(value: number): string {
    const fixed = Math.abs(value).toFixed(1);
    if (value > 0) return `+${fixed} pp`;
    if (value < 0) return `-${fixed} pp`;
    return "0.0 pp";
  }

  function shiftDeltaToneClass(delta: number): string {
    if (delta > 0) return "font-semibold text-primary-700-300";
    if (delta < 0) return "font-semibold text-warning-700-300";
    return "text-surface-600-400";
  }

  function swapSegments() {
    const nextA = selectedSegmentB;
    const nextB = selectedSegmentA;
    chosenSegmentA = nextA;
    chosenSegmentB = nextB;
  }

  function selectMode(mode: "year" | "compare", focusTab = false) {
    activeMode = mode;
    if (focusTab) {
      if (mode === "year") {
        yearTabEl?.focus();
      } else {
        compareTabEl?.focus();
      }
    }
  }

  function handleModeTabKeydown(event: KeyboardEvent) {
    if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
      event.preventDefault();
      selectMode(activeMode === "year" ? "compare" : "year", true);
    } else if (event.key === "Home") {
      event.preventDefault();
      selectMode("year", true);
    } else if (event.key === "End") {
      event.preventDefault();
      selectMode("compare", true);
    }
  }

  function downloadMarkdownFile(markdown: string, filename: string) {
    const blob = new Blob([markdown], {
      type: "text/markdown;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    link.style.display = "none";
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => {
      URL.revokeObjectURL(url);
    }, 1000);
  }

  function handleExportMarkdown() {
    if (!wrapUp) return;
    const markdown = formatReadingYearWrapUpMarkdown(wrapUp, comparison);
    const filename = buildWrapUpMarkdownFilename(wrapUp.year);
    downloadMarkdownFile(markdown, filename);
    onSuccess?.(`Exported ${wrapUp.year} reading wrap-up as Markdown.`);
  }

  function handleExportSegmentComparisonMarkdown() {
    if (!segmentComparison) return;
    const markdown = formatSegmentComparisonMarkdown(segmentComparison);
    const filename = buildSegmentComparisonMarkdownFilename(
      segmentComparison.segmentA.label,
      segmentComparison.segmentB.label,
    );
    downloadMarkdownFile(markdown, filename);
    onSuccess?.(
      `Exported ${segmentComparison.segmentA.label} vs ${segmentComparison.segmentB.label} comparison as Markdown.`,
    );
  }

  function handlePrintWrapUp() {
    if (typeof window !== "undefined" && typeof window.print === "function") {
      window.print();
    }
  }
</script>

<div
  data-reading-wrap-up-section
  data-reading-wrap-up-open={sectionOpen ? "true" : "false"}
  class="mt-4 border-t border-surface-300-700/40 pt-4"
>
  <div
    class="flex flex-wrap items-center justify-between gap-2 print:hidden"
    data-wrap-up-header
  >
    <div class="flex min-w-0 flex-wrap items-center gap-2">
      <Calendar
        size={15}
        class="shrink-0 text-primary-600-400"
        aria-hidden="true"
      />
      <h3 class="text-sm font-semibold text-surface-950-50">Year in review</h3>
      {#if wrapUp}
        <span
          class="rounded-full bg-surface-200-800 px-2 py-0.5 text-xs text-surface-700-300 tabular-nums"
          data-reading-wrap-up-summary
        >
          {wrapUp.year} · {wrapUp.totalCompletions.toLocaleString("en-US")}
          {wrapUp.totalCompletions === 1 ? " completion" : " completions"}
          {#if wrapUp.rereadCompletions > 0}
            · {wrapUp.rereadCompletions.toLocaleString("en-US")}
            {wrapUp.rereadCompletions === 1 ? " reread" : " rereads"}
          {/if}
        </span>
      {:else}
        <span class="text-xs text-surface-600-400">
          Add completion dates to review your reading year
        </span>
      {/if}
    </div>
    <button
      type="button"
      id="reading-wrap-up-toggle"
      data-reading-wrap-up-toggle
      class="btn btn-xs btn-reflow focus-ring min-h-9 preset-tonal-surface"
      aria-expanded={sectionOpen}
      aria-controls="reading-wrap-up-body"
      onclick={() => (sectionOpen = !sectionOpen)}
    >
      <span>{sectionOpen ? "Hide wrap-up" : "Show wrap-up"}</span>
      <ChevronDown
        size={14}
        aria-hidden="true"
        class={sectionOpen
          ? "rotate-180 transition-transform motion-reduce:transition-none"
          : "transition-transform motion-reduce:transition-none"}
      />
    </button>
  </div>

  {#if sectionOpen}
    <div
      id="reading-wrap-up-body"
      data-reading-wrap-up-body
      data-wrap-up-mode={activeMode}
      class="mt-3 space-y-4"
    >
      <div
        role="tablist"
        aria-label="Reading wrap-up view"
        data-wrap-up-mode-switch
        class="inline-flex flex-wrap gap-1 rounded-xl border border-surface-300-700/50 bg-surface-100-900/70 p-1 print:hidden"
      >
        <button
          bind:this={yearTabEl}
          type="button"
          role="tab"
          id="wrap-up-tab-year"
          data-wrap-up-mode-tab="year"
          aria-selected={activeMode === "year"}
          aria-controls="wrap-up-panel-year"
          tabindex={activeMode === "year" ? 0 : -1}
          class={`btn btn-xs btn-reflow focus-ring min-h-9 rounded-lg px-3 transition-colors motion-reduce:transition-none ${activeMode === "year" ? "preset-tonal-primary font-semibold" : "text-surface-700-300 hover:bg-surface-200-800/70"}`}
          onclick={() => selectMode("year")}
          onkeydown={handleModeTabKeydown}
        >
          Year in review
        </button>
        <button
          bind:this={compareTabEl}
          type="button"
          role="tab"
          id="wrap-up-tab-compare"
          data-wrap-up-mode-tab="compare"
          aria-selected={activeMode === "compare"}
          aria-controls="wrap-up-panel-compare"
          tabindex={activeMode === "compare" ? 0 : -1}
          class={`btn btn-xs btn-reflow focus-ring min-h-9 rounded-lg px-3 transition-colors motion-reduce:transition-none ${activeMode === "compare" ? "preset-tonal-primary font-semibold" : "text-surface-700-300 hover:bg-surface-200-800/70"}`}
          onclick={() => selectMode("compare")}
          onkeydown={handleModeTabKeydown}
        >
          Compare segments
        </button>
      </div>

      {#if activeMode === "compare" && segmentComparison}
        {@const segA = segmentComparison.segmentA}
        {@const segB = segmentComparison.segmentB}
        {@const segmentShiftCards: {
          key: "genre" | "length" | "format" | "mood" | "pace";
          title: string;
          emptyText: string;
          shifts: readonly SegmentDimensionShift[];
        }[] = [
          {
            key: "genre",
            title: "Genre",
            emptyText: "No genres recorded in either segment.",
            shifts: segmentComparison.genreShifts,
          },
          {
            key: "length",
            title: "Length bucket",
            emptyText: "No books in either segment.",
            shifts: segmentComparison.lengthShifts,
          },
          {
            key: "format",
            title: "Format",
            emptyText: "No books in either segment.",
            shifts: segmentComparison.formatShifts,
          },
          {
            key: "mood",
            title: "Mood",
            emptyText: "No moods recorded in either segment.",
            shifts: segmentComparison.moodShifts,
          },
          {
            key: "pace",
            title: "Pace",
            emptyText: "No pace recorded in either segment.",
            shifts: segmentComparison.paceShifts,
          },
        ]}
        <div
          role="tabpanel"
          id="wrap-up-panel-compare"
          aria-labelledby="wrap-up-tab-compare"
          data-segment-compare-panel
          class="space-y-4"
        >
          <div
            data-segment-compare-controls
            class="flex flex-wrap items-end justify-between gap-3 rounded-xl border border-surface-300-700/40 bg-surface-100-900/50 p-3 print:hidden"
          >
            <div class="flex min-w-0 flex-wrap items-end gap-2.5">
              <div class="flex min-w-0 flex-col gap-1">
                <label
                  for="segment-compare-a-select"
                  class="text-xs font-medium text-surface-700-300"
                >
                  Segment A
                </label>
                <select
                  id="segment-compare-a-select"
                  data-segment-compare-a
                  class="select focus-ring min-h-10 min-w-40 max-w-full bg-surface-50-950 px-3 text-sm"
                  value={selectedSegmentA}
                  onchange={(event) => {
                    chosenSegmentA = event.currentTarget.value;
                  }}
                >
                  {#each segmentOptionGroups as group (group.key)}
                    <optgroup label={group.label}>
                      {#each group.options as option (option.id)}
                        <option value={option.id}>{option.label}</option>
                      {/each}
                    </optgroup>
                  {/each}
                </select>
              </div>

              <button
                type="button"
                data-segment-compare-swap
                class="btn btn-xs btn-reflow focus-ring min-h-10 preset-tonal-surface border border-surface-300-700/60"
                aria-label="Swap Segment A and Segment B"
                onclick={swapSegments}
              >
                <ArrowLeftRight size={14} aria-hidden="true" />
                <span>Swap</span>
              </button>

              <div class="flex min-w-0 flex-col gap-1">
                <label
                  for="segment-compare-b-select"
                  class="text-xs font-medium text-surface-700-300"
                >
                  Segment B
                </label>
                <select
                  id="segment-compare-b-select"
                  data-segment-compare-b
                  class="select focus-ring min-h-10 min-w-40 max-w-full bg-surface-50-950 px-3 text-sm"
                  value={selectedSegmentB}
                  onchange={(event) => {
                    chosenSegmentB = event.currentTarget.value;
                  }}
                >
                  {#each segmentOptionGroups as group (group.key)}
                    <optgroup label={group.label}>
                      {#each group.options as option (option.id)}
                        <option value={option.id}>{option.label}</option>
                      {/each}
                    </optgroup>
                  {/each}
                </select>
              </div>
            </div>

            <div class="flex flex-wrap items-center gap-2">
              <button
                type="button"
                data-segment-compare-export-md
                class="btn btn-xs btn-reflow focus-ring min-h-10 preset-tonal-primary"
                onclick={handleExportSegmentComparisonMarkdown}
              >
                <Download size={14} aria-hidden="true" />
                <span>Export Markdown</span>
              </button>
            </div>
          </div>

          <div class="hidden print:block" data-segment-compare-print-heading>
            <h2 class="text-xl font-bold text-surface-950-50">
              Segment Comparison: {segA.label} vs {segB.label}
            </h2>
          </div>

          {#if segA.coverageNotice || segB.coverageNotice}
            <div
              data-segment-compare-notices
              class="space-y-1.5 rounded-xl border border-warning-500/40 bg-warning-500/10 p-3 text-xs text-surface-900-100"
              role="note"
            >
              {#if segA.coverageNotice}
                <p data-segment-compare-notice="a" class="text-reflow">
                  <span class="font-semibold">Segment A ({segA.label}):</span>
                  {segA.coverageNotice}
                </p>
              {/if}
              {#if segB.coverageNotice}
                <p data-segment-compare-notice="b" class="text-reflow">
                  <span class="font-semibold">Segment B ({segB.label}):</span>
                  {segB.coverageNotice}
                </p>
              {/if}
            </div>
          {/if}

          <div
            data-segment-compare-summary
            class="space-y-2.5 rounded-xl border border-primary-500/35 bg-primary-500/5 p-3.5"
          >
            <div class="flex flex-wrap items-baseline justify-between gap-2">
              <h4 class="text-xs font-semibold text-surface-950-50">
                {segA.label} vs {segB.label}
              </h4>
              <span class="text-xs text-surface-700-300 tabular-nums">
                Signed deltas ({segA.label} − {segB.label})
              </span>
            </div>

            <div class="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
              <div
                data-segment-summary-stat="books"
                class="rounded-lg border border-surface-300-700/40 bg-surface-50-950/70 p-2.5 text-xs tabular-nums"
              >
                <p class="font-medium text-surface-700-300">Books</p>
                <p class="mt-0.5 text-base font-semibold text-surface-950-50">
                  {formatSignedInt(segmentComparison.bookCountDelta)}
                </p>
                <p class="text-surface-700-300">
                  {segA.bookCount.toLocaleString("en-US")} vs {segB.bookCount.toLocaleString("en-US")}
                </p>
              </div>

              <div
                data-segment-summary-stat="pages"
                class="rounded-lg border border-surface-300-700/40 bg-surface-50-950/70 p-2.5 text-xs tabular-nums"
              >
                <p class="font-medium text-surface-700-300">Average pages</p>
                <p class="mt-0.5 text-base font-semibold text-surface-950-50">
                  {segmentComparison.averagePagesDelta !== null
                    ? `${formatSignedInt(Math.round(segmentComparison.averagePagesDelta))} pages`
                    : "—"}
                </p>
                <p class="text-surface-700-300">
                  {segA.averagePages !== null
                    ? `${Math.round(segA.averagePages).toLocaleString("en-US")}p`
                    : "No pages"}
                  vs
                  {segB.averagePages !== null
                    ? `${Math.round(segB.averagePages).toLocaleString("en-US")}p`
                    : "No pages"}
                </p>
              </div>

              <div
                data-segment-summary-stat="rating"
                class="rounded-lg border border-surface-300-700/40 bg-surface-50-950/70 p-2.5 text-xs tabular-nums"
              >
                <p class="font-medium text-surface-700-300">Average rating</p>
                <p class="mt-0.5 text-base font-semibold text-surface-950-50">
                  {segmentComparison.meanRatingDelta !== null
                    ? formatSignedRating(segmentComparison.meanRatingDelta)
                    : "Unrated"}
                </p>
                <p class="text-surface-700-300">
                  {segA.meanRating !== null
                    ? `${segA.meanRating.toFixed(2)}★`
                    : "Unrated"}
                  vs
                  {segB.meanRating !== null
                    ? `${segB.meanRating.toFixed(2)}★`
                    : "Unrated"}
                </p>
              </div>
            </div>
          </div>

          {#if segA.bookCount === 0 || segB.bookCount === 0}
            <p
              data-segment-compare-empty
              class="text-reflow rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3 text-xs text-surface-700-300"
            >
              {#if segA.bookCount === 0 && segB.bookCount === 0}
                Both {segA.label} and {segB.label} currently have 0 loaded books.
              {:else if segA.bookCount === 0}
                {segA.label} currently has 0 loaded books; share deltas reflect {segB.label} alone.
              {:else}
                {segB.label} currently has 0 loaded books; share deltas reflect {segA.label} alone.
              {/if}
            </p>
          {/if}

          <div
            data-segment-compare-shifts
            class="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3"
          >
            {#each segmentShiftCards as card (card.key)}
              <div
                data-segment-shift-card={card.key}
                class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3.5 text-xs"
              >
                <div class="mb-2 flex items-baseline justify-between gap-2">
                  <h4 class="font-semibold text-surface-950-50">{card.title}</h4>
                  <span class="text-[11px] text-surface-600-400">
                    Largest share gap
                  </span>
                </div>
                {#if card.shifts.length > 0}
                  <ul class="space-y-2 tabular-nums">
                    {#each card.shifts as shift (shift.key)}
                      <li
                        data-segment-shift-row={shift.key}
                        class="space-y-0.5 border-b border-surface-300-700/25 pb-1.5 last:border-b-0 last:pb-0"
                      >
                        <div class="flex items-baseline justify-between gap-2">
                          <span class="min-w-0 truncate font-medium text-surface-900-100">
                            {shift.label}
                          </span>
                          <span
                            data-segment-shift-delta
                            class={`shrink-0 ${shiftDeltaToneClass(shift.percentageDelta)}`}
                          >
                            {formatSignedPp(shift.percentageDelta)}
                          </span>
                        </div>
                        <div class="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-0.5 text-[11px] text-surface-700-300">
                          <span>
                            {shift.segmentACount.toLocaleString("en-US")} ({shift.segmentAPercentage.toFixed(1)}%)
                            vs
                            {shift.segmentBCount.toLocaleString("en-US")} ({shift.segmentBPercentage.toFixed(1)}%)
                          </span>
                          <span>
                            {formatSignedInt(shift.countDelta)}
                            {#if shift.ratingDelta !== null}
                              · {formatSignedRating(shift.ratingDelta)}
                            {/if}
                          </span>
                        </div>
                      </li>
                    {/each}
                  </ul>
                {:else}
                  <p class="text-surface-700-300">{card.emptyText}</p>
                {/if}
              </div>
            {/each}
          </div>
        </div>
      {:else}
        <div
          role="tabpanel"
          id="wrap-up-panel-year"
          aria-labelledby="wrap-up-tab-year"
          class="space-y-4"
        >
      {#if wrapUp}
        <div
          data-wrap-up-controls
          class="flex flex-wrap items-end justify-between gap-3 rounded-xl border border-surface-300-700/40 bg-surface-100-900/50 p-3 print:hidden"
        >
          <div class="flex flex-wrap items-end gap-3">
            <div class="flex flex-col gap-1">
              <label
                for="reading-wrap-up-year-select"
                class="text-xs font-medium text-surface-700-300"
              >
                Wrap-up year
              </label>
              <select
                id="reading-wrap-up-year-select"
                data-reading-wrap-up-year
                class="select focus-ring min-h-10 min-w-28 bg-surface-50-950 px-3 text-sm tabular-nums"
                value={selectedYear}
                onchange={(event) => {
                  chosenYear = event.currentTarget.value;
                  chosenMonth = null;
                  selectedDayDate = null;
                }}
              >
                {#each availableYears as yearOption (yearOption)}
                  <option value={yearOption}>{yearOption}</option>
                {/each}
              </select>
            </div>
            {#if availableYears.length >= 2}
              <div class="flex flex-col gap-1">
                <label
                  for="reading-wrap-up-compare-select"
                  class="text-xs font-medium text-surface-700-300"
                >
                  Compare with
                </label>
                <select
                  id="reading-wrap-up-compare-select"
                  data-reading-wrap-up-compare
                  class="select focus-ring min-h-10 min-w-28 bg-surface-50-950 px-3 text-sm tabular-nums"
                  value={effectiveCompareYear}
                  onchange={(event) => {
                    compareYearChoice = event.currentTarget.value;
                  }}
                >
                  <option value="">None</option>
                  {#each compareYearOptions as yearOption (yearOption)}
                    <option value={yearOption}>{yearOption}</option>
                  {/each}
                </select>
              </div>
            {/if}
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <button
              type="button"
              data-wrap-up-export-md
              class="btn btn-xs btn-reflow focus-ring min-h-10 preset-tonal-primary"
              onclick={handleExportMarkdown}
            >
              <Download size={14} aria-hidden="true" />
              <span>Export Markdown</span>
            </button>
            <button
              type="button"
              data-wrap-up-print
              class="btn btn-xs btn-reflow focus-ring min-h-10 preset-tonal-surface border border-surface-300-700/60"
              onclick={handlePrintWrapUp}
            >
              <Printer size={14} aria-hidden="true" />
              <span>Print wrap-up</span>
            </button>
          </div>
        </div>

        <div class="hidden print:block" data-wrap-up-print-heading>
          <h2 class="text-xl font-bold text-surface-950-50">
            {comparison
              ? `${wrapUp.year} Reading Wrap-Up (vs ${comparison.baselineYear})`
              : `${wrapUp.year} Reading Wrap-Up`}
          </h2>
        </div>

        {#if comparison && baselineWrapUp}
          {@const activeFormatShifts = comparison.formatShifts.filter(
            (shift) => shift.primaryCount > 0 || shift.baselineCount > 0,
          )}
          {@const activeMoodShifts = comparison.moodShifts.slice(0, 6)}
          {@const activePaceShifts = comparison.paceShifts.filter(
            (shift) => shift.primaryCount > 0 || shift.baselineCount > 0,
          )}
          {@const showListeningDelta =
            wrapUp.totalListeningMinutes > 0 ||
            baselineWrapUp.totalListeningMinutes > 0}
          <div
            data-wrap-up-comparison
            class="space-y-3 rounded-xl border border-primary-500/35 bg-primary-500/5 p-3.5"
          >
            <div class="flex flex-wrap items-baseline justify-between gap-2">
              <h4 class="text-xs font-semibold text-surface-950-50">
                Year comparison: {comparison.primaryYear} vs {comparison.baselineYear}
              </h4>
              <span class="text-xs text-surface-700-300 tabular-nums">
                Signed deltas ({comparison.primaryYear} − {comparison.baselineYear})
              </span>
            </div>

            <div
              class={`grid grid-cols-1 gap-2.5 sm:grid-cols-2 ${showListeningDelta ? "xl:grid-cols-4" : "xl:grid-cols-3"}`}
              data-wrap-up-comparison-deltas
            >
              <div
                data-wrap-up-delta="completions"
                class="rounded-lg border border-surface-300-700/40 bg-surface-50-950/70 p-2.5 text-xs tabular-nums"
              >
                <p class="font-medium text-surface-700-300">Completions</p>
                <p class="mt-0.5 text-base font-semibold text-surface-950-50">
                  {formatSignedInt(comparison.completionsDelta)}
                </p>
                <p class="text-surface-700-300">
                  {wrapUp.totalCompletions.toLocaleString("en-US")} vs {baselineWrapUp.totalCompletions.toLocaleString("en-US")}
                  ({formatSignedInt(comparison.uniqueBooksDelta)} unique)
                </p>
              </div>

              <div
                data-wrap-up-delta="pages"
                class="rounded-lg border border-surface-300-700/40 bg-surface-50-950/70 p-2.5 text-xs tabular-nums"
              >
                <p class="font-medium text-surface-700-300">Pages read</p>
                <p class="mt-0.5 text-base font-semibold text-surface-950-50">
                  {formatSignedInt(comparison.totalPagesDelta)} pages
                </p>
                <p class="text-surface-700-300">
                  {wrapUp.totalPages.toLocaleString("en-US")} vs {baselineWrapUp.totalPages.toLocaleString("en-US")}
                </p>
              </div>

              {#if showListeningDelta}
                <div
                  data-wrap-up-delta="listening"
                  class="rounded-lg border border-surface-300-700/40 bg-surface-50-950/70 p-2.5 text-xs tabular-nums"
                >
                  <p class="font-medium text-surface-700-300">Listening time</p>
                  <p class="mt-0.5 text-base font-semibold text-surface-950-50">
                    {formatSignedListeningHours(comparison.listeningMinutesDelta)}
                  </p>
                  <p class="text-surface-700-300">
                    {wrapUp.formattedListeningHours} vs {baselineWrapUp.formattedListeningHours} hrs
                  </p>
                </div>
              {/if}

              <div
                data-wrap-up-delta="rating"
                class="rounded-lg border border-surface-300-700/40 bg-surface-50-950/70 p-2.5 text-xs tabular-nums"
              >
                <p class="font-medium text-surface-700-300">Average rating</p>
                <p class="mt-0.5 text-base font-semibold text-surface-950-50">
                  {comparison.meanRatingDelta !== null
                    ? formatSignedRating(comparison.meanRatingDelta)
                    : "Unrated"}
                </p>
                <p class="text-surface-700-300">
                  {wrapUp.meanRating !== null ? `${wrapUp.meanRating.toFixed(2)}★` : "Unrated"}
                  vs {baselineWrapUp.meanRating !== null ? `${baselineWrapUp.meanRating.toFixed(2)}★` : "Unrated"}
                </p>
              </div>
            </div>

            {#if activeFormatShifts.length > 0 || activeMoodShifts.length > 0 || activePaceShifts.length > 0}
              <div class="grid grid-cols-1 gap-3 md:grid-cols-3">
                {#if activeFormatShifts.length > 0}
                  <div
                    data-wrap-up-comparison-formats
                    class="rounded-lg border border-surface-300-700/40 bg-surface-50-950/70 p-2.5 text-xs"
                  >
                    <p class="mb-1.5 font-semibold text-surface-950-50">
                      Format mix shift
                    </p>
                    <ul class="space-y-1 tabular-nums">
                      {#each activeFormatShifts as shift (shift.key)}
                        <li class="flex items-center justify-between gap-2">
                          <span class="min-w-0 truncate text-surface-800-200">{shift.label}</span>
                          <span class="shrink-0 text-surface-700-300">
                            {shift.primaryCount} vs {shift.baselineCount} ({formatSignedInt(shift.countDelta)})
                          </span>
                        </li>
                      {/each}
                    </ul>
                  </div>
                {/if}

                {#if activeMoodShifts.length > 0}
                  <div
                    data-wrap-up-comparison-moods
                    class="rounded-lg border border-surface-300-700/40 bg-surface-50-950/70 p-2.5 text-xs"
                  >
                    <p class="mb-1.5 font-semibold text-surface-950-50">
                      Top mood shifts
                    </p>
                    <ul class="space-y-1 tabular-nums">
                      {#each activeMoodShifts as shift (shift.key)}
                        <li class="flex items-center justify-between gap-2">
                          <span class="min-w-0 truncate text-surface-800-200">{shift.label}</span>
                          <span class="shrink-0 text-surface-700-300">
                            {shift.primaryCount} vs {shift.baselineCount} ({formatSignedInt(shift.countDelta)})
                          </span>
                        </li>
                      {/each}
                    </ul>
                  </div>
                {/if}

                {#if activePaceShifts.length > 0}
                  <div
                    data-wrap-up-comparison-pace
                    class="rounded-lg border border-surface-300-700/40 bg-surface-50-950/70 p-2.5 text-xs"
                  >
                    <p class="mb-1.5 font-semibold text-surface-950-50">
                      Pace shift
                    </p>
                    <ul class="space-y-1 tabular-nums">
                      {#each activePaceShifts as shift (shift.key)}
                        <li class="flex items-center justify-between gap-2">
                          <span class="min-w-0 truncate text-surface-800-200">{shift.label}</span>
                          <span class="shrink-0 text-surface-700-300">
                            {shift.primaryCount} vs {shift.baselineCount} ({formatSignedInt(shift.countDelta)})
                          </span>
                        </li>
                      {/each}
                    </ul>
                  </div>
                {/if}
              </div>
            {/if}
          </div>
        {/if}

        <div
          class="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4"
          data-wrap-up-headlines
        >
          <div
            class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3"
            data-wrap-up-stat="completions"
          >
            <p class="text-xs font-medium text-surface-700-300">Completions</p>
            <p class="mt-1 text-2xl font-semibold text-surface-950-50 tabular-nums">
              {wrapUp.totalCompletions.toLocaleString("en-US")}
            </p>
            <p class="mt-0.5 text-xs text-surface-700-300 tabular-nums">
              {wrapUp.uniqueBooksFinished.toLocaleString("en-US")}
              {wrapUp.uniqueBooksFinished === 1 ? " unique book" : " unique books"}
              {#if wrapUp.rereadCompletions > 0}
                · {wrapUp.rereadCompletions.toLocaleString("en-US")}
                {wrapUp.rereadCompletions === 1 ? " reread" : " rereads"}
              {/if}
            </p>
          </div>

          <div
            class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3"
            data-wrap-up-stat="pages"
          >
            <p class="text-xs font-medium text-surface-700-300">Pages read</p>
            <p class="mt-1 text-2xl font-semibold text-surface-950-50 tabular-nums">
              {wrapUp.completionsWithPageCount > 0
                ? wrapUp.totalPages.toLocaleString("en-US")
                : "—"}
            </p>
            <p class="mt-0.5 text-xs text-surface-700-300 tabular-nums">
              {#if wrapUp.averagePages !== null}
                Avg {Math.round(wrapUp.averagePages).toLocaleString("en-US")} pages
                ({wrapUp.completionsWithPageCount} of {wrapUp.totalCompletions})
              {:else}
                No page counts recorded
              {/if}
            </p>
          </div>

          <div
            class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3"
            data-wrap-up-stat="rating"
          >
            <p class="text-xs font-medium text-surface-700-300">Average rating</p>
            <p class="mt-1 text-2xl font-semibold text-surface-950-50 tabular-nums">
              {wrapUp.meanRating !== null
                ? `${wrapUp.meanRating.toFixed(2)}★`
                : "Unrated"}
            </p>
            <p class="mt-0.5 text-xs text-surface-700-300 tabular-nums">
              {wrapUp.ratedCount.toLocaleString("en-US")} rated ·
              {wrapUp.unratedCount.toLocaleString("en-US")} unrated
            </p>
          </div>

          <div
            class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3"
            data-wrap-up-stat="busiest-month"
          >
            <p class="text-xs font-medium text-surface-700-300">Busiest month</p>
            <p class="text-reflow mt-1 text-lg font-semibold text-surface-950-50">
              {wrapUp.busiestMonth ? wrapUp.busiestMonth.label : "No monthly dates"}
            </p>
            <p class="mt-0.5 text-xs text-surface-700-300 tabular-nums">
              {#if wrapUp.busiestMonth}
                {wrapUp.busiestMonth.count.toLocaleString("en-US")}
                {wrapUp.busiestMonth.count === 1 ? " completion" : " completions"}
              {:else}
                Only year-only dates recorded
              {/if}
            </p>
          </div>
          {#if wrapUp.completionsWithAudioMinutes > 0}
            <div
              class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3"
              data-wrap-up-stat="listening"
            >
              <p class="text-xs font-medium text-surface-700-300">
                Listening time
              </p>
              <p class="mt-1 text-2xl font-semibold text-surface-950-50 tabular-nums">
                {wrapUp.formattedListeningHours} hrs
              </p>
              <p class="mt-0.5 text-xs text-surface-700-300 tabular-nums">
                {formatAudioDuration(wrapUp.totalListeningMinutes)} ({wrapUp.completionsWithAudioMinutes.toLocaleString("en-US")}
                {wrapUp.completionsWithAudioMinutes === 1
                  ? " audiobook"
                  : " audiobooks"})
              </p>
            </div>
          {/if}
        </div>

        {#if wrapUp.goalProgress.hasGoal}
          {@const activeWrapUpGoalCount =
            (wrapUp.goalProgress.booksTarget !== null ? 1 : 0) +
            (wrapUp.goalProgress.pagesTarget !== null ? 1 : 0) +
            (wrapUp.goalProgress.hoursTarget !== null ? 1 : 0)}
          <div
            data-wrap-up-goal
            class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3"
          >
            <p class="mb-2 text-xs font-semibold text-surface-950-50">
              {wrapUp.year} goal progress
            </p>
            <div
              class={`grid grid-cols-1 gap-3 ${activeWrapUpGoalCount >= 3 ? "md:grid-cols-3" : activeWrapUpGoalCount === 2 ? "md:grid-cols-2" : ""}`}
            >
              {#if wrapUp.goalProgress.booksTarget !== null && wrapUp.goalProgress.booksPercent !== null}
                <div class="space-y-1">
                  <div class="flex items-baseline justify-between gap-2 text-xs tabular-nums">
                    <span class="font-medium text-surface-950-50">Books</span>
                    <span class="text-surface-700-300">
                      {wrapUp.goalProgress.booksRead.toLocaleString("en-US")} /
                      {wrapUp.goalProgress.booksTarget.toLocaleString("en-US")}
                      ({Math.round(wrapUp.goalProgress.booksPercent)}%)
                    </span>
                  </div>
                  <div
                    role="progressbar"
                    aria-label={`${wrapUp.year} wrap-up books goal`}
                    aria-valuenow={wrapUp.goalProgress.booksRead}
                    aria-valuemin={0}
                    aria-valuemax={wrapUp.goalProgress.booksTarget}
                    class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                  >
                    <div
                      class="h-full rounded-full bg-primary-500 transition-[width] motion-reduce:transition-none"
                      style={`width: ${wrapUp.goalProgress.booksPercent.toFixed(1)}%`}
                    ></div>
                  </div>
                </div>
              {/if}
              {#if wrapUp.goalProgress.pagesTarget !== null && wrapUp.goalProgress.pagesPercent !== null}
                <div class="space-y-1">
                  <div class="flex items-baseline justify-between gap-2 text-xs tabular-nums">
                    <span class="font-medium text-surface-950-50">Pages</span>
                    <span class="text-surface-700-300">
                      {wrapUp.goalProgress.pagesRead.toLocaleString("en-US")} /
                      {wrapUp.goalProgress.pagesTarget.toLocaleString("en-US")}
                      ({Math.round(wrapUp.goalProgress.pagesPercent)}%)
                    </span>
                  </div>
                  <div
                    role="progressbar"
                    aria-label={`${wrapUp.year} wrap-up pages goal`}
                    aria-valuenow={wrapUp.goalProgress.pagesRead}
                    aria-valuemin={0}
                    aria-valuemax={wrapUp.goalProgress.pagesTarget}
                    class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                  >
                    <div
                      class="h-full rounded-full bg-primary-500 transition-[width] motion-reduce:transition-none"
                      style={`width: ${wrapUp.goalProgress.pagesPercent.toFixed(1)}%`}
                    ></div>
                  </div>
                </div>
              {/if}
              {#if wrapUp.goalProgress.hoursTarget !== null && wrapUp.goalProgress.hoursPercent !== null}
                <div class="space-y-1" data-wrap-up-goal-hours>
                  <div class="flex items-baseline justify-between gap-2 text-xs tabular-nums">
                    <span class="font-medium text-surface-950-50">
                      Listening hours
                    </span>
                    <span class="text-surface-700-300">
                      {formatListeningHours(wrapUp.goalProgress.listeningMinutes)} /
                      {wrapUp.goalProgress.hoursTarget.toLocaleString("en-US")} hrs
                      ({Math.round(wrapUp.goalProgress.hoursPercent)}%)
                    </span>
                  </div>
                  <div
                    role="progressbar"
                    aria-label={`${wrapUp.year} wrap-up listening hours goal`}
                    aria-valuenow={Math.round(wrapUp.goalProgress.listeningHours * 10) / 10}
                    aria-valuemin={0}
                    aria-valuemax={wrapUp.goalProgress.hoursTarget}
                    class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                  >
                    <div
                      class="h-full rounded-full bg-primary-500 transition-[width] motion-reduce:transition-none"
                      style={`width: ${wrapUp.goalProgress.hoursPercent.toFixed(1)}%`}
                    ></div>
                  </div>
                </div>
              {/if}
            </div>
          </div>
        {/if}

        <div
          data-wrap-up-monthly
          class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3.5"
        >
          <div class="mb-3 flex flex-wrap items-baseline justify-between gap-2">
            <h4 class="text-xs font-semibold text-surface-950-50">
              Monthly cadence ({wrapUp.year})
            </h4>
            <span class="text-xs text-surface-700-300 tabular-nums">
              {wrapUp.months
                .reduce((sum, bucket) => sum + bucket.count, 0)
                .toLocaleString("en-US")} dated by month
              {#if wrapUp.yearOnlyCount > 0}
                · {wrapUp.yearOnlyCount.toLocaleString("en-US")} year-only
              {/if}
            </span>
          </div>

          <div
            class="grid grid-cols-6 gap-2 sm:grid-cols-12"
            role="list"
            aria-label={`Monthly completions for ${wrapUp.year}`}
          >
            {#each wrapUp.months as bucket (bucket.month)}
              {@const isSelectedMonth = selectedMonth === bucket.month}
              <div
                role="listitem"
                data-wrap-up-month={bucket.month}
                class="flex flex-col items-center"
              >
                <button
                  type="button"
                  data-wrap-up-month-button={bucket.month}
                  aria-pressed={isSelectedMonth}
                  aria-label={`${bucket.label} ${wrapUp.year}: ${bucket.count} ${bucket.count === 1 ? "completion" : "completions"}. Show cover calendar`}
                  class={`focus-ring flex w-full flex-col items-center gap-1 rounded-lg px-1 py-1 transition-colors motion-reduce:transition-none ${isSelectedMonth ? "bg-primary-500/12 ring-1 ring-primary-500/40" : "hover:bg-surface-200-800/60"}`}
                  onclick={() => selectCalendarMonth(bucket.month)}
                >
                  <span class="text-xs font-medium text-surface-800-200 tabular-nums">
                    {bucket.count}
                  </span>
                  <div
                    class="flex h-20 w-full max-w-8 items-end rounded-md bg-surface-300-700/40 p-0.5"
                    aria-hidden="true"
                  >
                    <div
                      class={`w-full rounded-sm transition-[height] motion-reduce:transition-none ${bucket.count > 0 ? "bg-primary-500" : "bg-transparent"}`}
                      style={`height: ${bucket.count > 0 ? Math.max(10, bucket.percentage).toFixed(1) : "0"}%`}
                    ></div>
                  </div>
                  <span
                    class={`text-[11px] ${isSelectedMonth ? "font-semibold text-surface-950-50" : "text-surface-700-300"}`}
                  >
                    {bucket.shortLabel}
                  </span>
                </button>
              </div>
            {/each}
          </div>

          {#if monthlyCalendar}
            <div
              data-wrap-up-calendar
              class="mt-4 border-t border-surface-300-700/40 pt-3.5"
            >
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div class="flex min-w-0 flex-wrap items-baseline gap-2">
                  <h5 class="text-xs font-semibold text-surface-950-50">
                    {monthlyCalendar.monthLabel} {monthlyCalendar.yearString} cover calendar
                  </h5>
                  <span
                    data-wrap-up-calendar-summary
                    class="text-xs text-surface-700-300 tabular-nums"
                  >
                    {monthlyCalendar.dayDatedCount.toLocaleString("en-US")}
                    {monthlyCalendar.dayDatedCount === 1 ? " dated" : " dated"}
                    {#if monthlyCalendar.monthOnlyCompletions.length > 0}
                      · {monthlyCalendar.monthOnlyCompletions.length.toLocaleString("en-US")} month-only
                    {/if}
                  </span>
                </div>

                <div class="flex shrink-0 flex-nowrap items-center gap-1.5 print:hidden">
                  <button
                    type="button"
                    data-wrap-up-calendar-prev
                    class="btn btn-xs focus-ring min-h-8 min-w-8 shrink-0 px-1.5 preset-tonal-surface"
                    aria-label="Previous month"
                    disabled={selectedMonth <= 1}
                    onclick={() => selectCalendarMonth(selectedMonth - 1)}
                  >
                    <ChevronLeft size={14} aria-hidden="true" />
                  </button>
                  <label
                    for="reading-wrap-up-month-select"
                    class="sr-only"
                  >
                    Calendar month
                  </label>
                  <select
                    id="reading-wrap-up-month-select"
                    data-wrap-up-calendar-month
                    class="select focus-ring min-h-8 w-auto min-w-28 bg-surface-50-950 px-2.5 text-xs"
                    value={String(selectedMonth)}
                    onchange={(event) => {
                      selectCalendarMonth(Number(event.currentTarget.value));
                    }}
                  >
                    {#each wrapUp.months as monthOption (monthOption.month)}
                      <option value={String(monthOption.month)}>
                        {monthOption.label}
                      </option>
                    {/each}
                  </select>
                  <button
                    type="button"
                    data-wrap-up-calendar-next
                    class="btn btn-xs focus-ring min-h-8 min-w-8 shrink-0 px-1.5 preset-tonal-surface"
                    aria-label="Next month"
                    disabled={selectedMonth >= 12}
                    onclick={() => selectCalendarMonth(selectedMonth + 1)}
                  >
                    <ChevronRight size={14} aria-hidden="true" />
                  </button>
                </div>
              </div>

              <div
                class="mt-2.5 grid grid-cols-7 gap-1 text-center sm:gap-1.5"
                aria-hidden="true"
              >
                {#each monthlyCalendar.weekdayLabels as weekday (weekday)}
                  <span class="text-[11px] font-medium text-surface-600-400">
                    {weekday}
                  </span>
                {/each}
              </div>

              <div
                data-wrap-up-calendar-grid
                class="mt-1 grid grid-cols-7 gap-1 sm:gap-1.5"
              >
                {#each monthlyCalendar.cells as cell, cellIndex (cell.date ?? `pad-${cellIndex}`)}
                  {#if !cell.inMonth}
                    <div
                      class="min-h-14 rounded-lg bg-surface-200-800/20 sm:min-h-20"
                      aria-hidden="true"
                    ></div>
                  {:else if cell.books.length === 0}
                    <div
                      data-wrap-up-calendar-empty-day={cell.date}
                      class="flex min-h-14 flex-col justify-between rounded-lg border border-surface-300-700/25 bg-surface-100-900/30 p-1 sm:min-h-20 sm:p-1.5"
                    >
                      <span class="text-[11px] text-surface-600-400 tabular-nums">
                        {cell.dayOfMonth}
                      </span>
                    </div>
                  {:else}
                    {@const firstBook = cell.books[0]}
                    {@const showCoverImage = Boolean(
                      firstBook.coverUrl && !failedCoverUrls[firstBook.coverUrl],
                    )}
                    <button
                      type="button"
                      data-wrap-up-calendar-day={cell.date}
                      aria-pressed={selectedDayDate === cell.date}
                      aria-expanded={selectedDayDate === cell.date}
                      aria-label={`${monthlyCalendar.monthLabel} ${cell.dayOfMonth}, ${monthlyCalendar.yearString}: ${cell.books.length} ${cell.books.length === 1 ? "book" : "books"} finished — ${firstBook.title}${cell.overflowCount > 0 ? ` and ${cell.overflowCount} more` : ""}`}
                      class={`focus-ring group relative flex min-h-14 flex-col items-center justify-center overflow-hidden rounded-lg border p-1 transition-colors motion-reduce:transition-none sm:min-h-20 ${selectedDayDate === cell.date ? "border-primary-500 bg-primary-500/12 ring-2 ring-primary-500/40" : "border-surface-300-700/60 bg-surface-100-900/60 hover:border-primary-500/60 hover:bg-surface-200-800/60"}`}
                      onclick={() => cell.date && toggleCalendarDay(cell.date)}
                    >
                      <span class="absolute top-1 left-1 z-10 rounded bg-surface-950/75 px-1 py-0.5 text-[10px] leading-none font-semibold text-surface-50 tabular-nums">
                        {cell.dayOfMonth}
                      </span>
                      {#if cell.overflowCount > 0}
                        <span
                          data-wrap-up-calendar-overflow
                          class="absolute right-1 bottom-1 z-10 rounded-full bg-primary-600 px-1.5 py-0.5 text-[10px] leading-none font-bold text-white tabular-nums shadow-xs"
                        >
                          +{cell.overflowCount}
                        </span>
                      {/if}
                      <div class="relative aspect-[2/3] w-9 overflow-hidden rounded border border-surface-300-700/50 bg-surface-200-800 sm:w-11">
                        {#if showCoverImage && firstBook.coverUrl}
                          <img
                            src={firstBook.coverUrl}
                            alt=""
                            loading="lazy"
                            decoding="async"
                            class="h-full w-full object-cover"
                            onerror={() =>
                              firstBook.coverUrl &&
                              markCoverFailed(firstBook.coverUrl)}
                          />
                        {:else}
                          <div
                            data-wrap-up-calendar-fallback
                            class="flex h-full w-full flex-col items-center justify-center bg-gradient-to-br from-primary-500/20 to-surface-300-700/60 px-0.5 text-center"
                          >
                            <span class="text-xs font-bold tracking-tight text-surface-950-50">
                              {firstBook.titleInitials}
                            </span>
                            <span class="mt-0.5 line-clamp-2 w-full text-[8px] leading-tight text-surface-700-300">
                              {firstBook.title}
                            </span>
                          </div>
                        {/if}
                      </div>
                    </button>
                  {/if}
                {/each}
              </div>

              {#if selectedDayCell}
                <div
                  data-wrap-up-calendar-day-detail={selectedDayCell.date}
                  class="mt-3 rounded-xl border border-primary-500/35 bg-surface-100-900/75 p-3"
                >
                  <div class="mb-2 flex items-center justify-between gap-2">
                    <p class="text-xs font-semibold text-surface-950-50">
                      {monthlyCalendar.monthLabel} {selectedDayCell.dayOfMonth}, {monthlyCalendar.yearString}
                      <span class="font-normal text-surface-700-300 tabular-nums">
                        · {selectedDayCell.books.length}
                        {selectedDayCell.books.length === 1
                          ? " book finished"
                          : " books finished"}
                      </span>
                    </p>
                    <button
                      type="button"
                      data-wrap-up-calendar-day-close
                      class="btn btn-xs focus-ring min-h-8 preset-tonal-surface print:hidden"
                      aria-label="Close day details"
                      onclick={() => (selectedDayDate = null)}
                    >
                      <X size={13} aria-hidden="true" />
                      <span>Close</span>
                    </button>
                  </div>
                  <ul class="space-y-2">
                    {#each selectedDayCell.books as book (book.key)}
                      {@const showDetailCover = Boolean(
                        book.coverUrl && !failedCoverUrls[book.coverUrl],
                      )}
                      <li
                        data-wrap-up-calendar-detail-item
                        class="flex items-center gap-2.5 rounded-lg border border-surface-300-700/40 bg-surface-50-950/70 p-2 text-xs"
                      >
                        <div class="relative aspect-[2/3] w-8 shrink-0 overflow-hidden rounded border border-surface-300-700/50 bg-surface-200-800">
                          {#if showDetailCover && book.coverUrl}
                            <img
                              src={book.coverUrl}
                              alt=""
                              loading="lazy"
                              decoding="async"
                              class="h-full w-full object-cover"
                              onerror={() =>
                                book.coverUrl && markCoverFailed(book.coverUrl)}
                            />
                          {:else}
                            <div
                              data-wrap-up-calendar-fallback
                              class="flex h-full w-full items-center justify-center bg-gradient-to-br from-primary-500/20 to-surface-300-700/60 text-[11px] font-bold text-surface-950-50"
                            >
                              {book.titleInitials}
                            </div>
                          {/if}
                        </div>
                        <div class="min-w-0 flex-1">
                          <p class="text-reflow font-medium text-surface-950-50">
                            {book.title}
                          </p>
                          <p class="text-reflow text-surface-700-300">
                            {book.author}
                          </p>
                        </div>
                        <div class="flex shrink-0 flex-wrap items-center justify-end gap-1.5 tabular-nums">
                          {#if book.isReread}
                            <span
                              data-wrap-up-calendar-reread
                              class="rounded-full bg-primary-500/15 px-2 py-0.5 text-[11px] font-medium text-primary-700-300"
                            >
                              Reread
                            </span>
                          {/if}
                          <span class="font-medium text-surface-800-200">
                            {book.rating !== null
                              ? `${formatRating(book.rating)}★`
                              : "Unrated"}
                          </span>
                        </div>
                      </li>
                    {/each}
                  </ul>
                </div>
              {/if}

              {#if monthlyCalendar.monthOnlyCompletions.length > 0}
                <div
                  data-wrap-up-calendar-month-only
                  class="mt-3 rounded-lg bg-surface-200-800/60 px-2.5 py-2 text-xs text-surface-800-200"
                >
                  <p class="font-medium text-surface-950-50 tabular-nums">
                    Month-only completions ({monthlyCalendar.monthLabel} {monthlyCalendar.yearString}): {monthlyCalendar.monthOnlyCompletions.length.toLocaleString("en-US")}
                    {monthlyCalendar.monthOnlyCompletions.length === 1
                      ? " book"
                      : " books"} without a day of the month
                  </p>
                  <ul class="mt-1 space-y-0.5">
                    {#each monthlyCalendar.monthOnlyCompletions as book (book.key)}
                      <li class="flex flex-wrap items-baseline justify-between gap-2">
                        <span class="text-reflow min-w-0">
                          <span class="font-medium text-surface-950-50">
                            {book.title}
                          </span>
                          <span class="text-surface-700-300">
                            · {book.author}
                          </span>
                          {#if book.isReread}
                            <span class="ml-1 rounded-full bg-primary-500/15 px-1.5 py-0.5 text-[10px] font-medium text-primary-700-300">
                              Reread
                            </span>
                          {/if}
                        </span>
                        <span class="shrink-0 text-surface-700-300 tabular-nums">
                          {book.rating !== null
                            ? `${formatRating(book.rating)}★`
                            : "Unrated"}
                        </span>
                      </li>
                    {/each}
                  </ul>
                </div>
              {/if}
            </div>
          {/if}

          {#if wrapUp.yearOnlyCount > 0}
            <p
              data-wrap-up-year-only
              class="text-reflow mt-3 rounded-lg bg-surface-200-800/60 px-2.5 py-1.5 text-xs text-surface-800-200 tabular-nums"
            >
              Year-only completions ({wrapUp.year}): {wrapUp.yearOnlyCount.toLocaleString("en-US")}
              {wrapUp.yearOnlyCount === 1 ? " completion" : " completions"} recorded
              without a month — included in yearly totals above.
            </p>
          {/if}
        </div>

        <div class="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div
            data-wrap-up-format-mix
            class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3.5"
          >
            <h4 class="mb-2.5 text-xs font-semibold text-surface-950-50">
              Format mix
            </h4>
            <div class="space-y-2">
              {#each wrapUp.formatMix as bucket (bucket.key)}
                <div data-wrap-up-format={bucket.key} class="space-y-1">
                  <div class="flex items-center justify-between gap-2 text-xs tabular-nums">
                    <span class="text-surface-800-200">{bucket.label}</span>
                    <span class="text-surface-700-300">
                      {bucket.count.toLocaleString("en-US")} ({Math.round(bucket.percentage)}%)
                      {#if bucket.count > 0}
                        · {bucket.meanRating !== null
                          ? `${bucket.meanRating.toFixed(1)}★`
                          : "Unrated"}
                      {/if}
                    </span>
                  </div>
                  <div
                    class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                    aria-hidden="true"
                  >
                    <div
                      class={`h-full rounded-full transition-[width] motion-reduce:transition-none ${bucket.key === "unspecified" ? "bg-surface-500/70" : "bg-primary-500/80"}`}
                      style={`width: ${bucket.percentage.toFixed(1)}%`}
                    ></div>
                  </div>
                </div>
              {/each}
            </div>
          </div>

          <div
            data-wrap-up-ownership
            class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3.5"
          >
            <h4 class="mb-2.5 text-xs font-semibold text-surface-950-50">
              Ownership split
            </h4>
            <div class="space-y-2.5">
              <div data-wrap-up-owned="true" class="space-y-1">
                <div class="flex items-center justify-between gap-2 text-xs tabular-nums">
                  <span class="text-surface-800-200">Owned</span>
                  <span class="text-surface-700-300">
                    {wrapUp.ownership.ownedCount.toLocaleString("en-US")} ({Math.round(wrapUp.ownership.ownedPercentage)}%)
                  </span>
                </div>
                <div
                  class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                  aria-hidden="true"
                >
                  <div
                    class="h-full rounded-full bg-primary-500/80 transition-[width] motion-reduce:transition-none"
                    style={`width: ${wrapUp.ownership.ownedPercentage.toFixed(1)}%`}
                  ></div>
                </div>
              </div>

              <div data-wrap-up-owned="false" class="space-y-1">
                <div class="flex items-center justify-between gap-2 text-xs tabular-nums">
                  <span class="text-surface-800-200">Not owned</span>
                  <span class="text-surface-700-300">
                    {wrapUp.ownership.notOwnedCount.toLocaleString("en-US")} ({Math.round(wrapUp.ownership.notOwnedPercentage)}%)
                  </span>
                </div>
                <div
                  class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                  aria-hidden="true"
                >
                  <div
                    class="h-full rounded-full bg-surface-500/70 transition-[width] motion-reduce:transition-none"
                    style={`width: ${wrapUp.ownership.notOwnedPercentage.toFixed(1)}%`}
                  ></div>
                </div>
              </div>
            </div>
          </div>
        </div>

        <div class="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div
            data-wrap-up-moods
            class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3.5"
          >
            <h4 class="mb-2.5 text-xs font-semibold text-surface-950-50">
              Moods
            </h4>
            {#if wrapUp.moods.length > 0}
              <div class="space-y-2">
                {#each wrapUp.moods as mood (mood.key)}
                  <div data-wrap-up-mood={mood.key} class="space-y-1">
                    <div class="flex items-center justify-between gap-2 text-xs tabular-nums">
                      <span class="min-w-0 truncate text-surface-800-200">{mood.label}</span>
                      <span class="shrink-0 text-surface-700-300">
                        {mood.count.toLocaleString("en-US")} ({Math.round(mood.percentage)}%)
                        · {mood.meanRating !== null
                          ? `${mood.meanRating.toFixed(1)}★`
                          : "Unrated"}
                      </span>
                    </div>
                    <div
                      class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                      aria-hidden="true"
                    >
                      <div
                        class="h-full rounded-full bg-primary-500/80 transition-[width] motion-reduce:transition-none"
                        style={`width: ${mood.percentage.toFixed(1)}%`}
                      ></div>
                    </div>
                  </div>
                {/each}
              </div>
            {:else}
              <p data-wrap-up-moods-empty class="text-xs text-surface-700-300">
                No mood tags recorded for {wrapUp.year}.
              </p>
            {/if}
          </div>

          <div
            data-wrap-up-pace
            class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3.5"
          >
            <h4 class="mb-2.5 text-xs font-semibold text-surface-950-50">
              Pace
            </h4>
            {#if wrapUp.paces.some((bucket) => bucket.count > 0)}
              <div class="space-y-2">
                {#each wrapUp.paces as bucket (bucket.key)}
                  <div data-wrap-up-pace-bucket={bucket.key} class="space-y-1">
                    <div class="flex items-center justify-between gap-2 text-xs tabular-nums">
                      <span class="text-surface-800-200">{bucket.label}</span>
                      <span class="text-surface-700-300">
                        {bucket.count.toLocaleString("en-US")} ({Math.round(bucket.percentage)}%)
                        {#if bucket.count > 0}
                          · {bucket.meanRating !== null
                            ? `${bucket.meanRating.toFixed(1)}★`
                            : "Unrated"}
                        {/if}
                      </span>
                    </div>
                    <div
                      class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                      aria-hidden="true"
                    >
                      <div
                        class={`h-full rounded-full transition-[width] motion-reduce:transition-none ${bucket.count === 0 ? "bg-surface-500/70" : "bg-primary-500/80"}`}
                        style={`width: ${bucket.percentage.toFixed(1)}%`}
                      ></div>
                    </div>
                  </div>
                {/each}
              </div>
            {:else}
              <p data-wrap-up-pace-empty class="text-xs text-surface-700-300">
                No pace tags recorded for {wrapUp.year}.
              </p>
            {/if}
          </div>
        </div>

        <div
          data-wrap-up-world-coverage
          class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3.5"
        >
          <div class="mb-2.5 flex flex-wrap items-baseline justify-between gap-2">
            <h4 class="text-xs font-semibold text-surface-950-50">
              World &amp; translation coverage
            </h4>
            {#if wrapUp.worldCoverage.hasAnyCoverage}
              <p class="text-[11px] text-surface-700-300 tabular-nums" data-wrap-up-world-coverage-stats>
                {wrapUp.worldCoverage.translatedCount} translated ({Math.round(wrapUp.worldCoverage.translatedPercentage)}%) · {wrapUp.worldCoverage.distinctLanguageCount} {wrapUp.worldCoverage.distinctLanguageCount === 1 ? "language" : "languages"} · {wrapUp.worldCoverage.distinctCountryCount} {wrapUp.worldCoverage.distinctCountryCount === 1 ? "country" : "countries"} · {wrapUp.worldCoverage.coveredRegionCount}/6 regions
              </p>
            {/if}
          </div>
          {#if wrapUp.worldCoverage.hasAnyCoverage}
            <div class="grid grid-cols-1 gap-3 md:grid-cols-2">
              <div class="space-y-2.5">
                <div>
                  <p class="mb-1 text-[11px] font-medium text-surface-700-300">Languages</p>
                  {#if wrapUp.worldCoverage.topLanguages.length > 0}
                    <div class="flex flex-wrap gap-1.5" data-wrap-up-top-languages>
                      {#each wrapUp.worldCoverage.topLanguages as lang (lang.name)}
                        <span class="badge badge-sm preset-tonal-surface tabular-nums">
                          {lang.name} · {lang.count}
                        </span>
                      {/each}
                    </div>
                  {:else}
                    <p class="text-xs text-surface-600-400">No original languages tagged for {wrapUp.year}.</p>
                  {/if}
                </div>
                <div>
                  <p class="mb-1 text-[11px] font-medium text-surface-700-300">Countries</p>
                  {#if wrapUp.worldCoverage.topCountries.length > 0}
                    <div class="flex flex-wrap gap-1.5" data-wrap-up-top-countries>
                      {#each wrapUp.worldCoverage.topCountries as entry (entry.name)}
                        <span class="badge badge-sm preset-tonal-surface tabular-nums">
                          {entry.name} · {entry.count}
                        </span>
                      {/each}
                    </div>
                  {:else}
                    <p class="text-xs text-surface-600-400">No countries tagged for {wrapUp.year}.</p>
                  {/if}
                </div>
              </div>
              <div class="space-y-1.5" data-wrap-up-world-regions>
                <p class="text-[11px] font-medium text-surface-700-300">Regions covered</p>
                {#each wrapUp.worldCoverage.regions as region (region.region)}
                  <div class="space-y-1" data-wrap-up-region={region.region}>
                    <div class="flex items-center justify-between gap-2 text-xs tabular-nums">
                      <span class="text-surface-800-200">{region.region}</span>
                      <span class="text-surface-700-300">
                        {region.count.toLocaleString("en-US")}{#if region.distinctCountries > 0}{" · "}{region.distinctCountries} {region.distinctCountries === 1 ? "country" : "countries"}{/if}
                      </span>
                    </div>
                    <div
                      class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                      aria-hidden="true"
                    >
                      <div
                        class={`h-full rounded-full transition-[width] motion-reduce:transition-none ${region.count > 0 ? "bg-primary-500/80" : "bg-surface-500/40"}`}
                        style={`width: ${region.percentage.toFixed(1)}%`}
                      ></div>
                    </div>
                  </div>
                {/each}
              </div>
            </div>
          {:else}
            <p data-wrap-up-world-coverage-empty class="text-xs text-surface-700-300">
              No translation, language, or country metadata recorded for {wrapUp.year}.
            </p>
          {/if}
        </div>

        <div
          data-wrap-up-dewey-breakdown
          class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3.5"
        >
          <div class="mb-2.5 flex flex-wrap items-baseline justify-between gap-2">
            <h4 class="text-xs font-semibold text-surface-950-50">
              Dewey Decimal (000–999) breakdown
            </h4>
            <p
              class="text-[11px] text-surface-700-300 tabular-nums"
              data-wrap-up-dewey-stats
            >
              {wrapUp.deweyBreakdown.classifiedCount.toLocaleString("en-US")} classified · {wrapUp.deweyBreakdown.unclassifiedCount.toLocaleString("en-US")} unclassified
            </p>
          </div>
          {#if wrapUp.deweyBreakdown.classifiedCount > 0}
            <div
              class="grid grid-cols-1 gap-x-4 gap-y-2 sm:grid-cols-2"
              data-wrap-up-dewey-classes
            >
              {#each wrapUp.deweyBreakdown.classes as bucket (bucket.code)}
                <div class="space-y-1" data-wrap-up-dewey-class={bucket.code}>
                  <div class="flex items-center justify-between gap-2 text-xs tabular-nums">
                    <span class="min-w-0 truncate text-surface-800-200" title={`${bucket.range} · ${bucket.label}`}>
                      <span class="font-mono text-[11px] text-surface-600-400">{bucket.code}</span>
                      {" "}{bucket.shortLabel}
                    </span>
                    <span class="shrink-0 text-surface-700-300">
                      {bucket.count.toLocaleString("en-US")}{#if bucket.count > 0}{" "}({bucket.percentage}%){/if}
                    </span>
                  </div>
                  <div
                    class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                    aria-hidden="true"
                  >
                    <div
                      class={`h-full rounded-full transition-[width] motion-reduce:transition-none ${bucket.count > 0 ? "bg-primary-500/80" : "bg-surface-500/30"}`}
                      style={`width: ${wrapUp.deweyBreakdown.maxClassCount > 0 ? ((bucket.count / wrapUp.deweyBreakdown.maxClassCount) * 100).toFixed(1) : "0.0"}%`}
                    ></div>
                  </div>
                </div>
              {/each}
            </div>
          {:else}
            <p data-wrap-up-dewey-empty class="text-xs text-surface-700-300">
              No Dewey Decimal classifications recorded for {wrapUp.year} yet ({wrapUp.deweyBreakdown.unclassifiedCount.toLocaleString("en-US")} unclassified {wrapUp.deweyBreakdown.unclassifiedCount === 1 ? "book" : "books"}).
            </p>
          {/if}
        </div>

        <div class="grid grid-cols-1 gap-3 md:grid-cols-2">
          <div
            data-wrap-up-highlights
            class="space-y-3 rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3.5"
          >
            <h4 class="text-xs font-semibold text-surface-950-50">
              Yearly highlights
            </h4>

            {#if wrapUp.highestRatedBooks.length > 0}
              <div data-wrap-up-highest-rated>
                <p class="mb-1 text-[11px] font-medium text-surface-700-300">
                  Highest-rated reads
                </p>
                <ul class="space-y-1 text-xs">
                  {#each wrapUp.highestRatedBooks as book (`${book.title}-${book.author}`)}
                    <li class="flex items-baseline justify-between gap-2">
                      <span class="text-reflow min-w-0 text-surface-950-50">
                        <span class="font-medium">{book.title}</span>
                        <span class="text-surface-700-300"> · {book.author}</span>
                      </span>
                      <span class="shrink-0 font-medium text-surface-800-200 tabular-nums">
                        {formatRating(book.rating ?? 0)}★
                      </span>
                    </li>
                  {/each}
                </ul>
              </div>
            {/if}

            {#if wrapUp.longestBook && wrapUp.longestBook.pageCount !== null}
              <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <div
                  data-wrap-up-longest
                  class="rounded-lg bg-surface-200-800/50 p-2 text-xs"
                >
                  <p class="text-[11px] font-medium text-surface-700-300">
                    Longest book
                  </p>
                  <p class="text-reflow mt-0.5 font-medium text-surface-950-50">
                    {wrapUp.longestBook.title}
                  </p>
                  <p class="text-surface-700-300 tabular-nums">
                    {wrapUp.longestBook.pageCount.toLocaleString("en-US")} pages
                  </p>
                </div>
                {#if wrapUp.shortestBook && wrapUp.shortestBook.pageCount !== null}
                  <div
                    data-wrap-up-shortest
                    class="rounded-lg bg-surface-200-800/50 p-2 text-xs"
                  >
                    <p class="text-[11px] font-medium text-surface-700-300">
                      Shortest book
                    </p>
                    <p class="text-reflow mt-0.5 font-medium text-surface-950-50">
                      {wrapUp.shortestBook.title}
                    </p>
                    <p class="text-surface-700-300 tabular-nums">
                      {wrapUp.shortestBook.pageCount.toLocaleString("en-US")} pages
                    </p>
                  </div>
                {/if}
              </div>
            {/if}

            {#if wrapUp.longestAudiobook && wrapUp.longestAudiobook.audioMinutes != null}
              <div class="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <div
                  data-wrap-up-longest-audiobook
                  class="rounded-lg bg-surface-200-800/50 p-2 text-xs"
                >
                  <p class="text-[11px] font-medium text-surface-700-300">
                    Longest audiobook
                  </p>
                  <p class="text-reflow mt-0.5 font-medium text-surface-950-50">
                    {wrapUp.longestAudiobook.title}
                  </p>
                  <p class="text-surface-700-300 tabular-nums">
                    {formatAudioDuration(wrapUp.longestAudiobook.audioMinutes)}
                  </p>
                </div>
                {#if wrapUp.shortestAudiobook && wrapUp.shortestAudiobook.audioMinutes != null}
                  <div
                    data-wrap-up-shortest-audiobook
                    class="rounded-lg bg-surface-200-800/50 p-2 text-xs"
                  >
                    <p class="text-[11px] font-medium text-surface-700-300">
                      Shortest audiobook
                    </p>
                    <p class="text-reflow mt-0.5 font-medium text-surface-950-50">
                      {wrapUp.shortestAudiobook.title}
                    </p>
                    <p class="text-surface-700-300 tabular-nums">
                      {formatAudioDuration(wrapUp.shortestAudiobook.audioMinutes)}
                    </p>
                  </div>
                {/if}
              </div>
            {/if}
          </div>

          <div
            data-wrap-up-top-lists
            class="space-y-3 rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3.5"
          >
            <div>
              <h4 class="mb-2 text-xs font-semibold text-surface-950-50">
                Top genres
              </h4>
              {#if wrapUp.topGenres.length > 0}
                <div class="space-y-1.5">
                  {#each wrapUp.topGenres as genre (genre.key)}
                    <div class="space-y-0.5">
                      <div class="flex items-center justify-between gap-2 text-xs tabular-nums">
                        <span class="min-w-0 truncate text-surface-800-200">
                          {genre.name}
                        </span>
                        <span class="shrink-0 text-surface-700-300">
                          {genre.meanRating !== null
                            ? `${genre.count} · ${genre.meanRating.toFixed(1)}★`
                            : `${genre.count} · Unrated`}
                        </span>
                      </div>
                      <div
                        class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                        aria-hidden="true"
                      >
                        <div
                          class="h-full rounded-full bg-primary-500/75 transition-[width] motion-reduce:transition-none"
                          style={`width: ${genre.percentage.toFixed(1)}%`}
                        ></div>
                      </div>
                    </div>
                  {/each}
                </div>
              {:else}
                <p class="text-xs text-surface-700-300">No genre data recorded.</p>
              {/if}
            </div>

            <div class="border-t border-surface-300-700/40 pt-2.5">
              <h4 class="mb-2 text-xs font-semibold text-surface-950-50">
                Top authors
              </h4>
              {#if wrapUp.topAuthors.length > 0}
                <div class="space-y-1.5">
                  {#each wrapUp.topAuthors as author (author.key)}
                    <div class="space-y-0.5">
                      <div class="flex items-center justify-between gap-2 text-xs tabular-nums">
                        <span class="min-w-0 truncate text-surface-800-200">
                          {author.name}
                        </span>
                        <span class="shrink-0 text-surface-700-300">
                          {author.meanRating !== null
                            ? `${author.bookCount} · ${author.meanRating.toFixed(1)}★`
                            : `${author.bookCount} · Unrated`}
                        </span>
                      </div>
                      <div
                        class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                        aria-hidden="true"
                      >
                        <div
                          class="h-full rounded-full bg-primary-500/75 transition-[width] motion-reduce:transition-none"
                          style={`width: ${author.percentage.toFixed(1)}%`}
                        ></div>
                      </div>
                    </div>
                  {/each}
                </div>
              {:else}
                <p class="text-xs text-surface-700-300">No author data recorded.</p>
              {/if}
            </div>
          </div>
        </div>

        {#if wrapUp.spending.hasData}
          <div
            data-wrap-up-spending
            class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3.5"
          >
            <div class="flex flex-wrap items-baseline justify-between gap-2">
              <h4 class="text-xs font-semibold text-surface-950-50">
                Spending &amp; acquisition ({wrapUp.year})
              </h4>
              {#if wrapUp.spending.acquiredCount > 0}
                <span class="text-xs text-surface-700-300 tabular-nums">
                  {wrapUp.spending.acquiredCount.toLocaleString("en-US")}
                  {wrapUp.spending.acquiredCount === 1
                    ? " book acquired"
                    : " books acquired"}
                </span>
              {/if}
            </div>

            <div class="mt-2.5 grid grid-cols-1 gap-3 md:grid-cols-2">
              <div class="min-w-0 space-y-1.5" data-wrap-up-spending-totals>
                <p class="text-[11px] font-medium text-surface-700-300">
                  Yearly spend by date acquired
                </p>
                {#if wrapUp.spending.totalsByCurrency.length > 0}
                  <div class="flex flex-wrap gap-1.5">
                    {#each wrapUp.spending.totalsByCurrency as entry (entry.currencyKey)}
                      <span
                        data-wrap-up-currency={entry.currencyKey}
                        class="rounded-full border border-surface-300-700/60 bg-surface-200-800/60 px-2.5 py-0.5 text-xs font-semibold text-surface-950-50 tabular-nums"
                      >
                        {entry.formatted}
                        <span class="font-normal text-surface-700-300">
                          ({entry.pricedCount})
                        </span>
                      </span>
                    {/each}
                  </div>
                {:else if wrapUp.spending.freeCount > 0}
                  <p class="text-xs text-surface-800-200 tabular-nums">
                    {wrapUp.spending.freeCount.toLocaleString("en-US")} free /
                    zero-cost
                    {wrapUp.spending.freeCount === 1 ? " book" : " books"}
                  </p>
                {:else}
                  <p class="text-xs text-surface-700-300">
                    No purchase prices recorded for {wrapUp.year} acquisitions.
                  </p>
                {/if}
                {#if wrapUp.spending.totalsByCurrency.length > 0 && wrapUp.spending.freeCount > 0}
                  <p class="text-xs text-surface-700-300 tabular-nums">
                    + {wrapUp.spending.freeCount.toLocaleString("en-US")} free /
                    zero-cost
                    {wrapUp.spending.freeCount === 1 ? " book" : " books"}
                  </p>
                {/if}
                {#if wrapUp.spending.unparsedCount > 0}
                  <p
                    data-wrap-up-spending-unparsed
                    class="text-reflow text-xs text-surface-700-300"
                  >
                    {wrapUp.spending.unparsedCount.toLocaleString("en-US")}
                    unparsed
                    {wrapUp.spending.unparsedCount === 1 ? " price" : " prices"}
                    excluded from totals.
                  </p>
                {/if}
              </div>

              <div class="min-w-0 space-y-1.5" data-wrap-up-spending-sources>
                <p class="text-[11px] font-medium text-surface-700-300">
                  Top acquisition sources
                </p>
                {#if wrapUp.spending.topSources.length > 0}
                  <div class="flex flex-wrap gap-1.5">
                    {#each wrapUp.spending.topSources as source (source.key)}
                      <span
                        class="rounded-full border border-surface-300-700/60 bg-surface-200-800/60 px-2.5 py-0.5 text-xs text-surface-800-200 tabular-nums"
                      >
                        {source.name}: {source.count}
                      </span>
                    {/each}
                  </div>
                {:else}
                  <p class="text-xs text-surface-700-300">
                    No acquisition sources recorded.
                  </p>
                {/if}
              </div>
            </div>
          </div>
        {/if}

        {#if wrapUp.dnf.totalCount > 0 || wrapUp.dnf.hasMoreUnloaded}
          <div
            data-wrap-up-dnf
            class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3.5"
          >
            <div class="flex flex-wrap items-baseline justify-between gap-2">
              <h4 class="text-xs font-semibold text-surface-950-50">
                Did Not Finish (library decisions)
              </h4>
              <span class="text-xs text-surface-700-300 tabular-nums">
                {wrapUp.dnf.totalCount.toLocaleString("en-US")} total ·
                {wrapUp.dnf.situationalCount.toLocaleString("en-US")} situational ·
                {wrapUp.dnf.tasteAffectingCount.toLocaleString("en-US")} taste-affecting
              </span>
            </div>

            {#if wrapUp.dnf.byReason.length > 0}
              <div class="mt-2 flex flex-wrap gap-1.5">
                {#each wrapUp.dnf.byReason as reason (reason.key)}
                  <span
                    class="rounded-full border border-surface-300-700/60 bg-surface-200-800/60 px-2.5 py-0.5 text-xs text-surface-800-200 tabular-nums"
                  >
                    {reason.label} ({reason.situational ? "situational" : "taste"}): {reason.count}
                  </span>
                {/each}
              </div>
            {/if}

            {#if wrapUp.dnf.hasMoreUnloaded}
              <p
                data-wrap-up-dnf-unloaded-note
                class="text-reflow mt-2 text-xs text-surface-700-300"
              >
                Additional decisions are not loaded yet; load more in Decisions to include all DNF entries.
              </p>
            {/if}
          </div>
        {/if}
      {:else}
        <p
          data-wrap-up-empty
          class="rounded-xl border border-surface-300-700/40 bg-surface-50-950/60 p-3 text-xs text-surface-700-300"
        >
          No completed books with explicit read dates yet. Add a year, month, or date to finished books to generate your annual wrap-up.
        </p>
      {/if}
        </div>
      {/if}
    </div>
  {/if}
</div>
