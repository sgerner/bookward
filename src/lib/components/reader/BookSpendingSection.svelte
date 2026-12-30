<script lang="ts">
  import { onDestroy, tick } from "svelte";
  import {
    ChevronDown,
    Printer,
    Receipt,
    RotateCcw,
    SlidersHorizontal,
    Tag,
  } from "@lucide/svelte";
  import { BOOK_FORMAT_OPTIONS, type BookFormat } from "#lib/book-format.js";
  import {
    computeBookSpendingAnalytics,
    DEFAULT_LIBRARY_SAVINGS_VALUES,
    formatShelfAgeDays,
    loadLibrarySavingsDefaultValues,
    MAX_LIBRARY_SAVINGS_VALUE,
    MIN_LIBRARY_SAVINGS_VALUE,
    resetLibrarySavingsDefaultValues,
    saveLibrarySavingsDefaultValues,
    type LibrarySavingsFormatValues,
  } from "#lib/book-spending.js";
  import { createChecklistPrintController } from "#lib/printable-checklist.js";
  import {
    buildValuationSchedule,
    collectActiveOwnedCopies,
    COPY_LABEL_COLUMN_OPTIONS,
    DEFAULT_COPY_LABEL_COLUMNS,
    DEFAULT_COPY_LABEL_START_POSITION,
    MAX_COPY_LABEL_START_POSITION,
    normalizeCopyLabelColumns,
    normalizeCopyLabelStartPosition,
    type CopyLabelColumns,
    type CopyLabelStyle,
    type PrintableCopySourceItem,
  } from "#lib/printable-copy-sheets.js";
  import PrintableCopyLabelsSheet from "./PrintableCopyLabelsSheet.svelte";
  import PrintableValuationSheet from "./PrintableValuationSheet.svelte";

  let {
    readItems = [],
    shortlistBooks = [],
    shortlistCount = 0,
    shortlistLoaded = true,
    todayIsoDate = "",
    profileId = undefined,
    profileLabel = undefined,
  }: {
    readItems: readonly PrintableCopySourceItem[];
    shortlistBooks?: readonly PrintableCopySourceItem[];
    shortlistCount?: number;
    shortlistLoaded?: boolean;
    todayIsoDate?: string;
    profileId?: string | null;
    profileLabel?: string | null;
  } = $props();

  let sectionOpen = $state(false);
  let valuationSettingsOpen = $state(false);
  let labelOptionsOpen = $state(false);
  let valuationPrintActive = $state(false);
  let labelsPrintActive = $state(false);
  let labelStyle = $state<CopyLabelStyle>("spine");
  let labelColumns = $state<CopyLabelColumns>(DEFAULT_COPY_LABEL_COLUMNS);
  let labelStartPosition = $state<number>(DEFAULT_COPY_LABEL_START_POSITION);
  let defaultRetailValues = $state<LibrarySavingsFormatValues>({
    ...DEFAULT_LIBRARY_SAVINGS_VALUES,
  });

  const valuationPrintController = createChecklistPrintController({
    setActive: (active) => {
      valuationPrintActive = active;
    },
  });

  const labelsPrintController = createChecklistPrintController({
    setActive: (active) => {
      labelsPrintActive = active;
    },
  });

  onDestroy(() => {
    valuationPrintController.cleanup();
    labelsPrintController.cleanup();
  });

  $effect(() => {
    defaultRetailValues = loadLibrarySavingsDefaultValues(
      profileId ?? undefined,
    );
  });

  function handleFormatValueInput(format: BookFormat, event: Event) {
    const input = event.currentTarget as HTMLInputElement;
    const raw = input.value.trim();
    if (!raw) return;
    const parsed = Number(raw);
    if (!Number.isFinite(parsed) || parsed < MIN_LIBRARY_SAVINGS_VALUE) return;
    defaultRetailValues = saveLibrarySavingsDefaultValues(
      { ...defaultRetailValues, [format]: parsed },
      profileId ?? undefined,
    );
  }

  function handleResetDefaultValues() {
    defaultRetailValues = resetLibrarySavingsDefaultValues(
      profileId ?? undefined,
    );
  }

  const analytics = $derived(
    computeBookSpendingAnalytics(readItems, {
      shortlistItems: shortlistBooks,
      shortlistCount,
      shortlistLoaded,
      referenceDate: todayIsoDate || undefined,
      defaultRetailValues,
    }),
  );

  const activeCopies = $derived(
    collectActiveOwnedCopies(readItems, shortlistBooks),
  );

  const valuationSchedule = $derived(buildValuationSchedule(activeCopies));

  const resolvedProfileLabel = $derived(
    profileLabel?.trim() || "Bookward Library",
  );

  async function handlePrintValuation() {
    if (activeCopies.length === 0) return;
    labelsPrintController.cleanup();
    await valuationPrintController.trigger(() => tick());
  }

  async function handlePrintLabels() {
    if (activeCopies.length === 0) return;
    valuationPrintController.cleanup();
    await labelsPrintController.trigger(() => tick());
  }

  function handleLabelStyleChange(event: Event) {
    const select = event.currentTarget as HTMLSelectElement;
    labelStyle = select.value === "ex-libris" ? "ex-libris" : "spine";
  }

  function handleLabelColumnsChange(event: Event) {
    const select = event.currentTarget as HTMLSelectElement;
    labelColumns = normalizeCopyLabelColumns(select.value);
  }

  function handleLabelStartPositionInput(event: Event) {
    const input = event.currentTarget as HTMLInputElement;
    const raw = input.value.trim();
    if (!raw) return;
    labelStartPosition = normalizeCopyLabelStartPosition(raw);
  }

  const summaryPill = $derived.by(() => {
    const parts: string[] = [];
    if (analytics.totalsByCurrency.length > 0) {
      parts.push(
        analytics.totalsByCurrency
          .slice(0, 2)
          .map((entry) => entry.formatted)
          .join(" · "),
      );
      if (analytics.totalsByCurrency.length > 2) {
        parts.push(`+${analytics.totalsByCurrency.length - 2} more`);
      }
    } else if (analytics.freeCount > 0) {
      parts.push(
        `${analytics.freeCount.toLocaleString("en-US")} free / zero-cost`,
      );
    }
    if (analytics.backlog.ownedUnreadCount > 0) {
      parts.push(
        `${analytics.backlog.ownedUnreadCount.toLocaleString("en-US")} owned unread`,
      );
    }
    if (parts.length === 0 && analytics.topSources.length > 0) {
      parts.push(
        `${analytics.topSources.length.toLocaleString("en-US")} ${analytics.topSources.length === 1 ? "source" : "sources"}`,
      );
    }
    return parts.join(" · ");
  });
</script>

<div
  data-book-spending-section
  data-book-spending-open={sectionOpen ? "true" : "false"}
  class="mt-4 border-t border-surface-300-700/40 pt-4 print:hidden"
>
  <div
    class="flex flex-wrap items-center justify-between gap-2"
    data-book-spending-header
  >
    <div class="flex min-w-0 flex-wrap items-center gap-2">
      <Receipt
        size={15}
        class="shrink-0 text-primary-700-300"
        aria-hidden="true"
      />
      <h3 class="text-sm font-semibold text-surface-950-50">
        Spending &amp; acquisition
      </h3>
      {#if summaryPill}
        <span
          class="rounded-full bg-surface-200-800 px-2 py-0.5 text-xs text-surface-700-300 tabular-nums"
          data-book-spending-summary
        >
          {summaryPill}
        </span>
      {:else if analytics.backlog.unloadedShortlist}
        <span
          class="text-xs text-surface-700-300"
          data-book-spending-summary
        >
          Open Shortlist to include saved books
        </span>
      {:else}
        <span class="text-xs text-surface-700-300">
          Add purchase prices or sources to track book spending
        </span>
      {/if}
    </div>
    <button
      type="button"
      id="book-spending-toggle"
      data-book-spending-toggle
      class="btn btn-xs btn-reflow focus-ring min-h-9 preset-tonal-surface"
      aria-expanded={sectionOpen}
      aria-controls="book-spending-body"
      onclick={() => (sectionOpen = !sectionOpen)}
    >
      <span>{sectionOpen ? "Hide spending" : "Show spending"}</span>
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
      id="book-spending-body"
      data-book-spending-body
      class="mt-3 space-y-4"
    >
      {#if analytics.hasData || analytics.backlog.unloadedShortlist}
        <div
          class="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-3"
          data-book-spending-headlines
        >
          <div
            class="rounded-container bg-surface-500/10 p-3"
            data-spending-card="totals"
          >
            <p class="text-xs font-medium text-surface-700-300">
              Tracked book spend
            </p>
            {#if analytics.totalsByCurrency.length > 0}
              <div class="mt-1.5 flex flex-wrap gap-1.5">
                {#each analytics.totalsByCurrency as entry (entry.currencyKey)}
                  <span
                    data-spending-currency={entry.currencyKey}
                    class="rounded-full bg-surface-500/10 px-2.5 py-0.5 text-sm font-semibold text-surface-950-50 tabular-nums"
                  >
                    {entry.formatted}
                  </span>
                {/each}
              </div>
              <p class="mt-1.5 text-xs text-surface-700-300 tabular-nums">
                {analytics.pricedCount.toLocaleString("en-US")} priced
                {analytics.pricedCount === 1 ? "book" : "books"}
                {#if analytics.freeCount > 0}
                  · {analytics.freeCount.toLocaleString("en-US")} free / zero-cost
                {/if}
              </p>
            {:else if analytics.freeCount > 0}
              <p class="mt-1 text-xl font-semibold text-surface-950-50 tabular-nums">
                {analytics.freeCount.toLocaleString("en-US")} free
              </p>
              <p class="mt-0.5 text-xs text-surface-700-300">
                No paid purchase prices recorded yet
              </p>
            {:else}
              <p class="mt-1 text-xl font-semibold text-surface-950-50 tabular-nums">
                —
              </p>
              <p class="mt-0.5 text-xs text-surface-700-300">
                No numeric purchase prices recorded
              </p>
            {/if}
          </div>

          <div
            class="rounded-container bg-surface-500/10 p-3"
            data-spending-card="backlog"
          >
            <p class="text-xs font-medium text-surface-700-300">
              Owned unread backlog
            </p>
            {#if analytics.backlog.unloadedShortlist}
              <p class="mt-1 text-xl font-semibold text-surface-950-50 tabular-nums">
                —
              </p>
              <p
                data-spending-unloaded-shortlist-note
                class="text-reflow mt-1 text-xs text-surface-700-300"
              >
                {analytics.backlog.shortlistTotalCount.toLocaleString("en-US")}
                saved
                {analytics.backlog.shortlistTotalCount === 1 ? "book is" : "books are"}
                not loaded yet; open Shortlist to include owned unread backlog value.
              </p>
            {:else}
              <p class="mt-1 text-xl font-semibold text-surface-950-50 tabular-nums">
                {analytics.backlog.ownedUnreadCount.toLocaleString("en-US")}
                <span class="text-xs font-normal text-surface-700-300">
                  {analytics.backlog.ownedUnreadCount === 1
                    ? "owned unread book"
                    : "owned unread books"}
                </span>
              </p>
              {#if analytics.backlog.totalsByCurrency.length > 0}
                <div class="mt-1.5 flex flex-wrap gap-1.5">
                  {#each analytics.backlog.totalsByCurrency as entry (entry.currencyKey)}
                    <span
                      data-backlog-currency={entry.currencyKey}
                      class="rounded-full bg-surface-500/10 px-2 py-0.5 text-xs font-semibold text-surface-950-50 tabular-nums"
                    >
                      {entry.formatted}
                    </span>
                  {/each}
                </div>
              {:else if analytics.backlog.ownedUnreadCount > 0}
                <p class="mt-0.5 text-xs text-surface-700-300">
                  {#if analytics.backlog.freeCount > 0}
                    {analytics.backlog.freeCount.toLocaleString("en-US")} free /
                    zero-cost
                  {:else}
                    No purchase prices recorded on owned shortlist books
                  {/if}
                </p>
              {:else}
                <p class="mt-0.5 text-xs text-surface-700-300">
                  No owned books currently on your shortlist
                </p>
              {/if}
            {/if}
          </div>

          <div
            class="rounded-container bg-surface-500/10 p-3"
            data-spending-card="sources"
          >
            <p class="text-xs font-medium text-surface-700-300">
              Top acquisition source
            </p>
            {#if analytics.topSources.length > 0}
              <p class="mt-1 truncate text-lg font-semibold text-surface-950-50">
                {analytics.topSources[0].name}
              </p>
              <p class="mt-0.5 text-xs text-surface-700-300 tabular-nums">
                {analytics.topSources[0].count.toLocaleString("en-US")}
                {analytics.topSources[0].count === 1 ? "book" : "books"}
                ({Math.round(analytics.topSources[0].percentage)}% of tagged)
              </p>
            {:else}
              <p class="mt-1 text-xl font-semibold text-surface-950-50 tabular-nums">
                —
              </p>
              <p class="mt-0.5 text-xs text-surface-700-300">
                No acquisition sources recorded yet
              </p>
            {/if}
          </div>

          <div
            class="rounded-container bg-surface-500/10 p-3"
            data-spending-card="replacement"
          >
            <p class="text-xs font-medium text-surface-700-300">
              Active replacement value
            </p>
            {#if analytics.replacementValue.totalsByCurrency.length > 0}
              <div class="mt-1.5 flex flex-wrap gap-1.5">
                {#each analytics.replacementValue.totalsByCurrency as entry (entry.currencyKey)}
                  <span
                    data-replacement-currency={entry.currencyKey}
                    class="rounded-full bg-surface-500/10 px-2.5 py-0.5 text-sm font-semibold text-surface-950-50 tabular-nums"
                  >
                    {entry.formatted}
                  </span>
                {/each}
              </div>
              <p
                data-replacement-breakdown
                class="mt-1.5 text-xs text-surface-700-300 tabular-nums"
              >
                {#if analytics.replacementValue.explicitCount > 0 && analytics.replacementValue.fallbackCount > 0}
                  {analytics.replacementValue.explicitCount.toLocaleString("en-US")}
                  explicit ·
                  {analytics.replacementValue.fallbackCount.toLocaleString("en-US")}
                  from purchase price
                {:else if analytics.replacementValue.explicitCount > 0}
                  {analytics.replacementValue.explicitCount.toLocaleString("en-US")}
                  explicit
                  {analytics.replacementValue.explicitCount === 1 ? "copy" : "copies"}
                {:else}
                  {analytics.replacementValue.fallbackCount.toLocaleString("en-US")}
                  from purchase price
                {/if}
              </p>
            {:else}
              <p class="mt-1 text-xl font-semibold text-surface-950-50 tabular-nums">
                —
              </p>
              <p class="mt-0.5 text-xs text-surface-700-300">
                No active copies with replacement or purchase value
              </p>
            {/if}

            {#if activeCopies.length > 0}
              <div
                data-copy-print-actions
                class="mt-2.5 flex flex-wrap items-center gap-1.5 border-t border-surface-300-700/30 pt-2.5"
              >
                <button
                  type="button"
                  data-print-valuation-btn
                  class="btn btn-xs btn-reflow focus-ring min-h-9 preset-tonal-surface"
                  onclick={() => void handlePrintValuation()}
                >
                  <Printer size={12} aria-hidden="true" />
                  <span>Print valuation schedule</span>
                </button>
                <button
                  type="button"
                  data-copy-labels-toggle
                  class="btn btn-xs btn-reflow focus-ring min-h-9 preset-tonal-surface"
                  aria-expanded={labelOptionsOpen}
                  aria-controls="copy-labels-options"
                  onclick={() => (labelOptionsOpen = !labelOptionsOpen)}
                >
                  <Tag size={12} aria-hidden="true" />
                  <span>Print copy labels</span>
                </button>
              </div>

              {#if labelOptionsOpen}
                <div
                  id="copy-labels-options"
                  data-copy-labels-options
                  class="mt-2 space-y-2 border-t border-surface-300-700/30 pt-2"
                >
                  <div class="grid grid-cols-1 gap-2 sm:grid-cols-3">
                    <div class="space-y-1">
                      <label
                        for="copy-labels-style"
                        class="block text-xs font-medium text-surface-700-300"
                      >
                        Layout style
                      </label>
                      <select
                        id="copy-labels-style"
                        data-copy-labels-style
                        value={labelStyle}
                        onchange={handleLabelStyleChange}
                        class="select focus-ring min-h-9 w-full px-2 py-1 text-xs"
                      >
                        <option value="spine">Spine labels</option>
                        <option value="ex-libris">Ex-libris</option>
                      </select>
                    </div>
                    <div class="space-y-1">
                      <label
                        for="copy-labels-columns"
                        class="block text-xs font-medium text-surface-700-300"
                      >
                        Grid columns
                      </label>
                      <select
                        id="copy-labels-columns"
                        data-copy-labels-columns
                        value={String(labelColumns)}
                        onchange={handleLabelColumnsChange}
                        class="select focus-ring min-h-9 w-full px-2 py-1 text-xs"
                      >
                        {#each COPY_LABEL_COLUMN_OPTIONS as cols (cols)}
                          <option value={String(cols)}>{cols} columns</option>
                        {/each}
                      </select>
                    </div>
                    <div class="space-y-1">
                      <label
                        for="copy-labels-start-position"
                        class="block text-xs font-medium text-surface-700-300"
                      >
                        Start position
                      </label>
                      <input
                        id="copy-labels-start-position"
                        data-copy-labels-start-position
                        type="number"
                        min={DEFAULT_COPY_LABEL_START_POSITION}
                        max={MAX_COPY_LABEL_START_POSITION}
                        step="1"
                        value={labelStartPosition}
                        oninput={handleLabelStartPositionInput}
                        class="input focus-ring min-h-9 w-full px-2 py-1 text-xs tabular-nums"
                      />
                    </div>
                  </div>
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <span class="text-xs text-surface-700-300 tabular-nums">
                      {activeCopies.length.toLocaleString("en-US")} active
                      {activeCopies.length === 1 ? "copy" : "copies"}
                      {#if labelStartPosition > 1}
                        · skipping {(labelStartPosition - 1).toLocaleString("en-US")}
                        used
                        {labelStartPosition - 1 === 1 ? "label" : "labels"}
                      {/if}
                    </span>
                    <button
                      type="button"
                      data-print-copy-labels-btn
                      class="btn btn-xs btn-reflow focus-ring min-h-9 preset-filled-primary-500"
                      onclick={() => void handlePrintLabels()}
                    >
                      <Printer size={12} aria-hidden="true" />
                      <span>Print labels</span>
                    </button>
                  </div>
                </div>
              {/if}
            {/if}
          </div>

          <div
            class="rounded-container bg-surface-500/10 p-3"
            data-spending-card="disposal"
          >
            <p class="text-xs font-medium text-surface-700-300">
              Disposal proceeds
            </p>
            {#if analytics.disposalProceeds.totalsByCurrency.length > 0}
              <div class="mt-1.5 flex flex-wrap gap-1.5">
                {#each analytics.disposalProceeds.totalsByCurrency as entry (entry.currencyKey)}
                  <span
                    data-disposal-currency={entry.currencyKey}
                    class="rounded-full bg-surface-500/10 px-2.5 py-0.5 text-sm font-semibold text-surface-950-50 tabular-nums"
                  >
                    {entry.formatted}
                  </span>
                {/each}
              </div>
              <p
                data-disposal-breakdown
                class="mt-1.5 text-xs text-surface-700-300 tabular-nums"
              >
                {analytics.disposalProceeds.deaccessionedCount.toLocaleString("en-US")}
                unhauled
                {analytics.disposalProceeds.deaccessionedCount === 1 ? "copy" : "copies"}
                ({analytics.disposalProceeds.proceedsCount.toLocaleString("en-US")}
                with proceeds)
              </p>
            {:else if analytics.disposalProceeds.deaccessionedCount > 0}
              <p class="mt-1 text-xl font-semibold text-surface-950-50 tabular-nums">
                {analytics.disposalProceeds.deaccessionedCount.toLocaleString("en-US")}
                <span class="text-xs font-normal text-surface-700-300">
                  {analytics.disposalProceeds.deaccessionedCount === 1
                    ? "unhauled copy"
                    : "unhauled copies"}
                </span>
              </p>
              <p class="mt-0.5 text-xs text-surface-700-300">
                No resale proceeds recorded
              </p>
            {:else}
              <p class="mt-1 text-xl font-semibold text-surface-950-50 tabular-nums">
                —
              </p>
              <p class="mt-0.5 text-xs text-surface-700-300">
                No unhauled copies recorded yet
              </p>
            {/if}
          </div>

          <div
            class="rounded-container bg-surface-500/10 p-3"
            data-spending-card="library-savings"
          >
            <div class="flex flex-wrap items-center justify-between gap-2">
              <p class="text-xs font-medium text-surface-700-300">
                Library borrowing savings
              </p>
              <button
                type="button"
                data-library-savings-settings-toggle
                class="btn btn-xs btn-reflow focus-ring min-h-9 preset-tonal-surface"
                aria-expanded={valuationSettingsOpen}
                aria-controls="library-savings-settings"
                onclick={() => (valuationSettingsOpen = !valuationSettingsOpen)}
              >
                <SlidersHorizontal size={12} aria-hidden="true" />
                <span>{valuationSettingsOpen ? "Hide values" : "Default values"}</span>
              </button>
            </div>
            {#if analytics.librarySavings.borrowedCount > 0}
              {#if analytics.librarySavings.totalsByCurrency.length > 0}
                <div class="mt-1.5 flex flex-wrap gap-1.5">
                  {#each analytics.librarySavings.totalsByCurrency as entry (entry.currencyKey)}
                    <span
                      data-library-savings-currency={entry.currencyKey}
                      class="rounded-full bg-surface-500/10 px-2.5 py-0.5 text-sm font-semibold text-surface-950-50 tabular-nums"
                    >
                      {entry.formatted}
                    </span>
                  {/each}
                </div>
              {:else}
                <p class="mt-1 text-xl font-semibold text-surface-950-50 tabular-nums">
                  $0.00
                </p>
              {/if}
              <p
                data-library-savings-breakdown
                class="mt-1.5 text-xs text-surface-700-300 tabular-nums"
              >
                {analytics.librarySavings.borrowedCount.toLocaleString("en-US")}
                borrowed
                {analytics.librarySavings.borrowedCount === 1 ? "book" : "books"}
                {#if analytics.librarySavings.activeLoanCount > 0 && analytics.librarySavings.librarySourceCount > 0}
                  ({analytics.librarySavings.activeLoanCount.toLocaleString("en-US")}
                  active
                  {analytics.librarySavings.activeLoanCount === 1 ? "loan" : "loans"}
                  ·
                  {analytics.librarySavings.librarySourceCount.toLocaleString("en-US")}
                  library-tagged)
                {:else if analytics.librarySavings.activeLoanCount > 0}
                  (active
                  {analytics.librarySavings.activeLoanCount === 1 ? "loan" : "loans"})
                {:else}
                  (library-tagged)
                {/if}
                {#if analytics.librarySavings.estimatedValueCount > 0}
                  · {analytics.librarySavings.estimatedValueCount.toLocaleString("en-US")}
                  valued at default prices
                {/if}
              </p>
            {:else}
              <p class="mt-1 text-xl font-semibold text-surface-950-50 tabular-nums">
                —
              </p>
              <p class="mt-0.5 text-xs text-surface-700-300">
                No active borrowed loans or library-tagged books yet
              </p>
            {/if}
            <p
              data-library-savings-note
              class="text-reflow mt-1 text-xs text-surface-700-300"
            >
              Estimates reflect active borrowed loans and library-tagged items
              (returned loan history is not included).
            </p>
            {#if valuationSettingsOpen}
              <div
                id="library-savings-settings"
                data-library-savings-settings
                class="mt-2.5 space-y-2 border-t border-surface-300-700/30 pt-2.5"
              >
                <div class="grid grid-cols-1 gap-2 sm:grid-cols-3">
                  {#each BOOK_FORMAT_OPTIONS as option (option.value)}
                    <div class="space-y-1">
                      <label
                        for={`library-savings-default-${option.value}`}
                        class="block text-xs font-medium text-surface-700-300"
                      >
                        {option.label} ({analytics.librarySavings.defaultCurrencyKey})
                      </label>
                      <input
                        id={`library-savings-default-${option.value}`}
                        data-library-savings-input={option.value}
                        type="number"
                        min={MIN_LIBRARY_SAVINGS_VALUE}
                        max={MAX_LIBRARY_SAVINGS_VALUE}
                        step="0.5"
                        value={defaultRetailValues[option.value]}
                        oninput={(event) =>
                          handleFormatValueInput(option.value, event)}
                        class="input focus-ring min-h-9 w-full px-2 py-1 text-xs tabular-nums"
                      />
                    </div>
                  {/each}
                </div>
                <div class="flex flex-wrap items-center justify-between gap-2">
                  <span class="text-xs text-surface-700-300">
                    Unspecified formats use Print.
                  </span>
                  <button
                    type="button"
                    data-library-savings-reset
                    class="btn btn-xs btn-reflow focus-ring min-h-9 preset-tonal-surface"
                    onclick={handleResetDefaultValues}
                  >
                    <RotateCcw size={12} aria-hidden="true" />
                    <span>Reset defaults</span>
                  </button>
                </div>
              </div>
            {/if}
          </div>

          <div
            class="rounded-container bg-surface-500/10 p-3"
            data-spending-card="shelf-utilization"
          >
            <p class="text-xs font-medium text-surface-700-300">
              Owned-shelf utilization
            </p>
            {#if analytics.shelfUtilization.unloadedShortlist}
              <p class="mt-1 text-xl font-semibold text-surface-950-50 tabular-nums">
                {#if analytics.shelfUtilization.finishedOwnedCount > 0}
                  {analytics.shelfUtilization.finishedOwnedCount.toLocaleString("en-US")}
                  <span class="text-xs font-normal text-surface-700-300">
                    finished owned
                  </span>
                {:else}
                  —
                {/if}
              </p>
              <p
                data-shelf-utilization-unloaded-note
                class="text-reflow mt-1 text-xs text-surface-700-300"
              >
                Open Shortlist to include unread owned books and unread shelf age.
              </p>
            {:else if analytics.shelfUtilization.totalActiveOwnedCount > 0}
              <p
                data-shelf-utilization-rate
                class="mt-1 text-xl font-semibold text-surface-950-50 tabular-nums"
              >
                {Math.round(analytics.shelfUtilization.utilizationPercentage ?? 0)}%
                <span class="text-xs font-normal text-surface-700-300">
                  finished
                </span>
              </p>
              <p
                data-shelf-utilization-counts
                class="mt-0.5 text-xs text-surface-700-300 tabular-nums"
              >
                {analytics.shelfUtilization.finishedOwnedCount.toLocaleString("en-US")}
                of
                {analytics.shelfUtilization.totalActiveOwnedCount.toLocaleString("en-US")}
                active owned ·
                {analytics.shelfUtilization.unreadOwnedCount.toLocaleString("en-US")}
                unread
              </p>
              <div
                data-unread-shelf-age
                class="mt-1.5 space-y-0.5 border-t border-surface-300-700/30 pt-1.5 text-xs text-surface-700-300 tabular-nums"
              >
                {#if analytics.unreadShelfAge.datedUnreadCount > 0}
                  <p>
                    Median unread age:
                    <span class="font-medium text-surface-950-50">
                      {formatShelfAgeDays(analytics.unreadShelfAge.medianAgeDays ?? 0)}
                    </span>
                  </p>
                  <p class="truncate">
                    Oldest unread:
                    <span class="font-medium text-surface-950-50">
                      {formatShelfAgeDays(analytics.unreadShelfAge.oldestAgeDays ?? 0)}
                    </span>
                    {#if analytics.unreadShelfAge.oldestTitle}
                      · {analytics.unreadShelfAge.oldestTitle}
                    {/if}
                  </p>
                {:else if analytics.unreadShelfAge.undatedUnreadCount === 0}
                  <p>No unread owned books waiting</p>
                {/if}
                {#if analytics.unreadShelfAge.undatedUnreadCount > 0}
                  <p data-unread-shelf-age-undated>
                    {analytics.unreadShelfAge.undatedUnreadCount.toLocaleString("en-US")}
                    undated unread
                    {analytics.unreadShelfAge.undatedUnreadCount === 1
                      ? "book"
                      : "books"}
                    excluded from age
                  </p>
                {/if}
              </div>
            {:else}
              <p class="mt-1 text-xl font-semibold text-surface-950-50 tabular-nums">
                —
              </p>
              <p class="mt-0.5 text-xs text-surface-700-300">
                No active owned books recorded yet
              </p>
            {/if}
          </div>

          <div
            class="rounded-container bg-surface-500/10 p-3"
            data-spending-card="cost-per-finished"
          >
            <p class="text-xs font-medium text-surface-700-300">
              Cost per finished owned book
            </p>
            {#if analytics.costPerFinishedOwned.averagesByCurrency.length > 0}
              <div class="mt-1.5 flex flex-wrap gap-1.5">
                {#each analytics.costPerFinishedOwned.averagesByCurrency as entry (entry.currencyKey)}
                  <span
                    data-cost-per-finished-currency={entry.currencyKey}
                    class="rounded-full bg-surface-500/10 px-2.5 py-0.5 text-sm font-semibold text-surface-950-50 tabular-nums"
                  >
                    {entry.formattedAverage}
                  </span>
                {/each}
              </div>
              <p
                data-cost-per-finished-breakdown
                class="mt-1.5 text-xs text-surface-700-300 tabular-nums"
              >
                {analytics.costPerFinishedOwned.pricedCount.toLocaleString("en-US")}
                priced finished owned
                {analytics.costPerFinishedOwned.pricedCount === 1
                  ? "book"
                  : "books"}
                {#if analytics.costPerFinishedOwned.freeCount > 0}
                  ·
                  {analytics.costPerFinishedOwned.freeCount.toLocaleString("en-US")}
                  free
                {/if}
              </p>
            {:else if analytics.costPerFinishedOwned.freeCount > 0}
              <p class="mt-1 text-xl font-semibold text-surface-950-50 tabular-nums">
                {analytics.costPerFinishedOwned.freeCount.toLocaleString("en-US")}
                free
              </p>
              <p class="mt-0.5 text-xs text-surface-700-300">
                No paid prices recorded on finished owned books
              </p>
            {:else}
              <p class="mt-1 text-xl font-semibold text-surface-950-50 tabular-nums">
                —
              </p>
              <p class="mt-0.5 text-xs text-surface-700-300">
                No priced finished owned books yet
              </p>
            {/if}
          </div>
        </div>

        <div class="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div
            data-spending-yearly
            class="rounded-container bg-surface-500/10 p-3.5"
          >
            <h4 class="mb-2 text-xs font-semibold text-surface-950-50">
              Yearly spend by date acquired
            </h4>
            {#if analytics.yearlySpend.length > 0 || analytics.undatedSpend.acquiredCount > 0}
              <div class="space-y-2">
                {#each analytics.yearlySpend as bucket (bucket.year)}
                  <div
                    data-spending-year-row={bucket.year}
                    class="flex flex-wrap items-baseline justify-between gap-2 border-b border-surface-300-700/30 pb-1.5 text-xs last:border-b-0 last:pb-0"
                  >
                    <div class="flex items-baseline gap-2 tabular-nums">
                      <span class="font-semibold text-surface-950-50">
                        {bucket.year}
                      </span>
                      <span class="text-surface-700-300">
                        {bucket.acquiredCount.toLocaleString("en-US")}
                        {bucket.acquiredCount === 1 ? "book" : "books"}
                      </span>
                    </div>
                    <div class="flex flex-wrap items-center justify-end gap-1.5 tabular-nums">
                      {#if bucket.totalsByCurrency.length > 0}
                        {#each bucket.totalsByCurrency as entry (entry.currencyKey)}
                          <span
                            class="rounded-full bg-surface-200-800/70 px-2 py-0.5 font-medium text-surface-950-50"
                          >
                            {entry.formatted}
                          </span>
                        {/each}
                      {/if}
                      {#if bucket.freeCount > 0}
                        <span class="text-surface-700-300">
                          {bucket.freeCount.toLocaleString("en-US")} free
                        </span>
                      {/if}
                      {#if bucket.unparsedCount > 0}
                        <span class="text-surface-700-300">
                          {bucket.unparsedCount.toLocaleString("en-US")} unparsed
                        </span>
                      {/if}
                      {#if bucket.totalsByCurrency.length === 0 && bucket.freeCount === 0 && bucket.unparsedCount === 0}
                        <span class="text-surface-700-300">No price</span>
                      {/if}
                    </div>
                  </div>
                {/each}
                {#if analytics.undatedSpend.acquiredCount > 0}
                  <div
                    data-spending-year-row="undated"
                    class="flex flex-wrap items-baseline justify-between gap-2 border-t border-surface-300-700/30 pt-1.5 text-xs"
                  >
                    <div class="flex items-baseline gap-2 tabular-nums">
                      <span class="font-medium text-surface-700-300">
                        Undated
                      </span>
                      <span class="text-surface-700-300">
                        {analytics.undatedSpend.acquiredCount.toLocaleString("en-US")}
                        {analytics.undatedSpend.acquiredCount === 1
                          ? "book"
                          : "books"}
                      </span>
                    </div>
                    <div class="flex flex-wrap items-center justify-end gap-1.5 tabular-nums">
                      {#each analytics.undatedSpend.totalsByCurrency as entry (entry.currencyKey)}
                        <span
                          class="rounded-full bg-surface-200-800/70 px-2 py-0.5 font-medium text-surface-950-50"
                        >
                          {entry.formatted}
                        </span>
                      {/each}
                      {#if analytics.undatedSpend.freeCount > 0}
                        <span class="text-surface-700-300">
                          {analytics.undatedSpend.freeCount.toLocaleString("en-US")}
                          free
                        </span>
                      {/if}
                    </div>
                  </div>
                {/if}
              </div>
            {:else}
              <p class="text-xs text-surface-700-300">
                Add acquisition dates (YYYY, YYYY-MM, or YYYY-MM-DD) to group
                book spending by year.
              </p>
            {/if}
          </div>

          <div
            data-spending-sources
            class="rounded-container bg-surface-500/10 p-3.5"
          >
            <h4 class="mb-2 text-xs font-semibold text-surface-950-50">
              Top acquisition sources
            </h4>
            {#if analytics.topSources.length > 0}
              <div class="space-y-1.5">
                {#each analytics.topSources as source (source.key)}
                  <div class="space-y-0.5">
                    <div class="flex items-center justify-between gap-2 text-xs tabular-nums">
                      <span class="min-w-0 truncate text-surface-800-200">
                        {source.name}
                      </span>
                      <span class="shrink-0 text-surface-700-300">
                        {source.count.toLocaleString("en-US")}
                      </span>
                    </div>
                    <div
                      class="h-1.5 w-full overflow-hidden rounded-full bg-surface-300-700/50"
                      aria-hidden="true"
                    >
                      <div
                        class="h-full rounded-full bg-primary-500/75 transition-[width] motion-reduce:transition-none"
                        style={`width: ${source.percentage.toFixed(1)}%`}
                      ></div>
                    </div>
                  </div>
                {/each}
              </div>
            {:else}
              <p class="text-xs text-surface-700-300">
                No acquisition sources recorded yet.
              </p>
            {/if}
          </div>
        </div>

        {#if analytics.unparsedCount > 0}
          <p
            data-spending-unparsed-note
            class="text-reflow rounded-container bg-surface-500/10 px-3 py-2 text-xs text-surface-700-300"
          >
            {analytics.unparsedCount.toLocaleString("en-US")} purchase
            {analytics.unparsedCount === 1 ? "price" : "prices"} could not be
            parsed as a numeric amount and
            {analytics.unparsedCount === 1 ? "was" : "were"} excluded from
            totals{#if analytics.unparsedSamples.length > 0}{" "}({analytics.unparsedSamples.map((sample) => `"${sample}"`).join(", ")}){/if}.
          </p>
        {/if}
      {:else}
        <p
          data-book-spending-empty
          class="rounded-container bg-surface-500/10 p-3 text-xs text-surface-700-300"
        >
          No purchase prices, acquisition dates, or sources recorded yet. Add
          shelf &amp; acquisition details on any read or shortlisted book to see
          spending totals, top sources, and owned unread backlog value.
        </p>
      {/if}
    </div>
  {/if}
</div>

<PrintableValuationSheet
  active={valuationPrintActive}
  schedule={valuationSchedule}
  unloadedShortlist={analytics.backlog.unloadedShortlist}
  unloadedShortlistCount={analytics.backlog.shortlistTotalCount}
/>

<PrintableCopyLabelsSheet
  active={labelsPrintActive}
  copies={activeCopies}
  style={labelStyle}
  columns={labelColumns}
  startPosition={labelStartPosition}
  profileLabel={resolvedProfileLabel}
  unloadedShortlist={analytics.backlog.unloadedShortlist}
  unloadedShortlistCount={analytics.backlog.shortlistTotalCount}
/>
