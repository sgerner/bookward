<script lang="ts">
  import { formatBookFormatLabel } from "#lib/book-format.js";
  import {
    formatChecklistPrintDate,
    resolveChecklistIsbn,
    type ChecklistItem,
  } from "#lib/printable-checklist.js";

  type Props = {
    active: boolean;
    source: "shortlist" | "custom-list";
    heading: string;
    description?: string;
    filterSummary?: string;
    items: readonly ChecklistItem[];
    numbered?: boolean;
    includeNotes?: boolean;
    printedDate?: string;
  };

  let {
    active,
    source,
    heading,
    description = "",
    filterSummary = "",
    items,
    numbered = false,
    includeNotes = false,
    printedDate = "",
  }: Props = $props();

  const resolvedDate = $derived(
    printedDate.trim() || formatChecklistPrintDate(),
  );
</script>

<section
  data-print-checklist-sheet
  data-print-checklist-source={source}
  data-print-checklist-active={active ? "true" : "false"}
  aria-label={`${heading} printable bookstore checklist`}
  class="hidden text-neutral-950"
>
  <header class="mb-3 border-b-2 border-neutral-900 pb-2">
    <div class="flex items-baseline justify-between gap-4">
      <h2
        data-print-checklist-heading
        class="text-lg font-bold tracking-tight text-neutral-950"
      >
        {heading}
      </h2>
      <p
        data-print-checklist-date
        class="shrink-0 text-xs text-neutral-700"
      >
        Printed {resolvedDate} · {items.length}
        {items.length === 1 ? "book" : "books"}
      </p>
    </div>
    {#if description.trim()}
      <p
        data-print-checklist-description
        class="mt-1 text-xs text-neutral-700"
      >
        {description.trim()}
      </p>
    {/if}
    {#if filterSummary.trim()}
      <p
        data-print-checklist-filter-summary
        class="mt-1 text-xs text-neutral-700"
      >
        {filterSummary.trim()}
      </p>
    {/if}
  </header>

  {#if items.length > 0}
    <ol data-print-checklist-rows class="m-0 list-none divide-y divide-neutral-300 p-0">
      {#each items as item, index (item.id)}
        {const isbn = $derived(resolveChecklistIsbn(item))}
        {const formatLabel = $derived(formatBookFormatLabel(item.bookFormat ?? null))}
        {const displayNumber = $derived(item.position ?? index + 1)}
        <li
          data-print-checklist-row
          class="flex items-start gap-2.5 py-1.5"
        >
          <span
            data-print-checklist-box
            aria-hidden="true"
            class="mt-0.5 inline-block h-3.5 w-3.5 shrink-0 rounded-[2px] border-[1.5px] border-neutral-900"
          ></span>
          {#if numbered}
            <span
              data-print-checklist-position
              class="w-6 shrink-0 text-right text-xs font-semibold tabular-nums text-neutral-700"
            >
              {displayNumber}.
            </span>
          {/if}
          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 text-sm leading-snug">
              <span data-print-checklist-title class="font-semibold text-neutral-950">
                {item.title}
              </span>
              {#if item.author}
                <span data-print-checklist-author class="text-xs text-neutral-800">
                  by {item.author}
                </span>
              {/if}
            </div>
            {#if item.seriesLabel || isbn || formatLabel}
              <div
                data-print-checklist-meta
                class="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] leading-tight text-neutral-700"
              >
                {#if item.seriesLabel}
                  <span data-print-checklist-series>{item.seriesLabel}</span>
                {/if}
                {#if isbn}
                  <span data-print-checklist-isbn class="font-mono tabular-nums">
                    ISBN {isbn}
                  </span>
                {/if}
                {#if formatLabel}
                  <span data-print-checklist-format>{formatLabel}</span>
                {/if}
              </div>
            {/if}
            {#if includeNotes && item.note?.trim()}
              <p
                data-print-checklist-note
                class="mt-1 text-[11px] italic leading-snug text-neutral-700"
              >
                Note: {item.note.trim()}
              </p>
            {/if}
          </div>
        </li>
      {/each}
    </ol>
  {/if}
</section>

<style>
  [data-print-checklist-sheet] {
    display: none;
    color: #111827;
    background: #ffffff;
    font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  }

  [data-print-checklist-sheet] header {
    margin-bottom: 0.75rem;
    border-bottom: 2px solid #111827;
    padding-bottom: 0.5rem;
  }

  [data-print-checklist-rows] {
    margin: 0;
    padding: 0;
    list-style: none;
  }

  [data-print-checklist-row] {
    display: flex;
    align-items: flex-start;
    gap: 0.625rem;
    padding: 0.4rem 0;
    border-bottom: 1px solid #d1d5db;
    break-inside: avoid;
    page-break-inside: avoid;
  }

  [data-print-checklist-row]:last-child {
    border-bottom: 0;
  }

  [data-print-checklist-box] {
    display: inline-block;
    width: 0.875rem;
    height: 0.875rem;
    margin-top: 0.15rem;
    flex-shrink: 0;
    border: 1.5px solid #111827;
    border-radius: 2px;
    background: #ffffff;
  }

  [data-print-checklist-position] {
    width: 1.5rem;
    flex-shrink: 0;
    text-align: right;
    font-size: 0.75rem;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: #374151;
    margin-top: 0.1rem;
  }
</style>
