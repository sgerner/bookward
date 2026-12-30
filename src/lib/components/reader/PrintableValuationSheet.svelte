<script lang="ts">
  import { formatChecklistPrintDate } from "#lib/printable-checklist.js";
  import type { ValuationSchedule } from "#lib/printable-copy-sheets.js";

  type Props = {
    active: boolean;
    schedule: ValuationSchedule;
    heading?: string;
    unloadedShortlist?: boolean;
    unloadedShortlistCount?: number;
    printedDate?: string;
  };

  let {
    active,
    schedule,
    heading = "Library Valuation Schedule",
    unloadedShortlist = false,
    unloadedShortlistCount = 0,
    printedDate = "",
  }: Props = $props();

  const resolvedDate = $derived(
    printedDate.trim() || formatChecklistPrintDate(),
  );
</script>

<section
  data-print-copy-sheet="valuation"
  data-print-valuation-sheet
  data-print-copy-sheet-active={active ? "true" : "false"}
  aria-label={`${heading} printable valuation schedule`}
  class="hidden text-neutral-950"
>
  {#if active}
  <header data-print-valuation-header>
    <div class="valuation-header-row">
      <h2 data-print-valuation-heading class="valuation-heading">
        {heading}
      </h2>
      <p data-print-valuation-meta class="valuation-meta">
        Printed {resolvedDate} · {schedule.totalCopies.toLocaleString("en-US")}
        active {schedule.totalCopies === 1 ? "copy" : "copies"}
      </p>
    </div>

    {#if schedule.totalsByCurrency.length > 0}
      <div data-print-valuation-summary class="valuation-summary-row">
        <span class="valuation-summary-label">Total replacement value:</span>
        {#each schedule.totalsByCurrency as entry (entry.currencyKey)}
          <span
            data-print-valuation-total={entry.currencyKey}
            class="valuation-summary-pill"
          >
            {entry.formatted}
          </span>
        {/each}
        {#if schedule.explicitCount > 0 || schedule.fallbackCount > 0}
          <span class="valuation-summary-breakdown">
            {#if schedule.explicitCount > 0 && schedule.fallbackCount > 0}
              ({schedule.explicitCount.toLocaleString("en-US")} explicit ·
              {schedule.fallbackCount.toLocaleString("en-US")} from purchase price)
            {:else if schedule.explicitCount > 0}
              ({schedule.explicitCount.toLocaleString("en-US")} explicit)
            {:else}
              ({schedule.fallbackCount.toLocaleString("en-US")} from purchase price)
            {/if}
          </span>
        {/if}
      </div>
    {/if}

    {#if unloadedShortlist}
      <p data-print-valuation-unloaded-note class="valuation-unloaded-note">
        Note: {unloadedShortlistCount > 0
          ? `${unloadedShortlistCount.toLocaleString("en-US")} saved ${unloadedShortlistCount === 1 ? "book is" : "books are"}`
          : "Saved shortlist books are"} not loaded yet and are omitted from this
        schedule. Open Shortlist to include unloaded shortlist copies.
      </p>
    {/if}
  </header>

  {#if schedule.groups.length > 0}
    <div data-print-valuation-groups class="valuation-groups">
      {#each schedule.groups as group (group.key)}
        <section
          data-print-valuation-shelf={group.key}
          class="valuation-shelf-group"
        >
          <div class="valuation-shelf-header">
            <h3 data-print-valuation-shelf-heading class="valuation-shelf-heading">
              {group.label}
            </h3>
            <span class="valuation-shelf-count">
              {group.copies.length.toLocaleString("en-US")}
              {group.copies.length === 1 ? "copy" : "copies"}
            </span>
          </div>

          <table class="valuation-table">
            <thead>
              <tr>
                <th scope="col" class="col-title">Title &amp; Author</th>
                <th scope="col" class="col-isbn">ISBN</th>
                <th scope="col" class="col-format">Format</th>
                <th scope="col" class="col-condition">Condition</th>
                <th scope="col" class="col-call">Call #</th>
                <th scope="col" class="col-verified">Verified</th>
                <th scope="col" class="col-value">Value</th>
              </tr>
            </thead>
            <tbody>
              {#each group.copies as copy (copy.key)}
                <tr data-print-valuation-row>
                  <td class="col-title">
                    <div data-print-valuation-title class="copy-title">
                      {copy.title}
                    </div>
                    {#if copy.author}
                      <div data-print-valuation-author class="copy-author">
                        {copy.author}
                      </div>
                    {/if}
                  </td>
                  <td data-print-valuation-isbn class="col-isbn mono">
                    {copy.isbn || "—"}
                  </td>
                  <td data-print-valuation-format class="col-format">
                    {copy.bookFormatLabel || "—"}
                  </td>
                  <td data-print-valuation-condition class="col-condition">
                    {copy.conditionLabel || "—"}
                  </td>
                  <td data-print-valuation-call class="col-call mono">
                    {copy.displayCallNumber || "—"}
                  </td>
                  <td data-print-valuation-verified class="col-verified mono">
                    {copy.lastVerifiedAt || "—"}
                  </td>
                  <td data-print-valuation-value class="col-value">
                    <span class="copy-value">{copy.formattedValue}</span>
                    {#if copy.valueSource === "purchase_fallback"}
                      <span class="copy-value-tag">purchase</span>
                    {/if}
                  </td>
                </tr>
              {/each}
            </tbody>
            <tfoot>
              <tr data-print-valuation-subtotal>
                <th scope="row" colspan="6" class="subtotal-label">
                  Shelf subtotal ({group.label})
                </th>
                <td class="col-value subtotal-values">
                  {#if group.totalsByCurrency.length > 0}
                    {#each group.totalsByCurrency as entry (entry.currencyKey)}
                      <span
                        data-print-valuation-shelf-subtotal={entry.currencyKey}
                        class="subtotal-amount"
                      >
                        {entry.formatted}
                      </span>
                    {/each}
                  {:else}
                    <span>—</span>
                  {/if}
                </td>
              </tr>
            </tfoot>
          </table>
        </section>
      {/each}
    </div>

    <footer data-print-valuation-grand-total class="valuation-grand-total">
      <div class="grand-total-label">
        Grand total ({schedule.totalCopies.toLocaleString("en-US")}
        active {schedule.totalCopies === 1 ? "copy" : "copies"})
      </div>
      <div class="grand-total-values">
        {#if schedule.totalsByCurrency.length > 0}
          {#each schedule.totalsByCurrency as entry (entry.currencyKey)}
            <span
              data-print-valuation-grand-currency={entry.currencyKey}
              class="grand-total-amount"
            >
              {entry.formatted}
            </span>
          {/each}
        {:else}
          <span>—</span>
        {/if}
      </div>
    </footer>
  {/if}
  {/if}
</section>

<style>
  [data-print-valuation-sheet] {
    display: none;
    color: #111827;
    background: #ffffff;
    font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    font-size: 11px;
    line-height: 1.35;
  }

  [data-print-valuation-header] {
    margin-bottom: 0.75rem;
    border-bottom: 2px solid #111827;
    padding-bottom: 0.5rem;
  }

  .valuation-header-row {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 1rem;
  }

  .valuation-heading {
    margin: 0;
    font-size: 1.125rem;
    font-weight: 700;
    letter-spacing: -0.01em;
    color: #111827;
  }

  .valuation-meta {
    margin: 0;
    flex-shrink: 0;
    font-size: 0.75rem;
    color: #374151;
    font-variant-numeric: tabular-nums;
  }

  .valuation-summary-row {
    margin-top: 0.375rem;
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 0.375rem;
    font-size: 0.75rem;
    font-variant-numeric: tabular-nums;
  }

  .valuation-summary-label {
    font-weight: 600;
    color: #111827;
  }

  .valuation-summary-pill {
    display: inline-block;
    border: 1px solid #9ca3af;
    border-radius: 9999px;
    padding: 0.05rem 0.5rem;
    font-weight: 700;
    color: #111827;
  }

  .valuation-summary-breakdown {
    color: #4b5563;
  }

  .valuation-unloaded-note {
    margin: 0.375rem 0 0;
    border: 1px solid #9ca3af;
    border-radius: 3px;
    padding: 0.25rem 0.5rem;
    font-size: 0.7rem;
    color: #1f2937;
    background: #f9fafb;
  }

  .valuation-groups {
    display: flex;
    flex-direction: column;
    gap: 0.875rem;
  }

  .valuation-shelf-group {
    margin: 0;
  }

  .valuation-shelf-header {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 0.5rem;
    border-bottom: 1.5px solid #374151;
    padding-bottom: 0.2rem;
    margin-bottom: 0.25rem;
    break-after: avoid;
    page-break-after: avoid;
  }

  .valuation-shelf-heading {
    margin: 0;
    font-size: 0.875rem;
    font-weight: 700;
    color: #111827;
  }

  .valuation-shelf-count {
    font-size: 0.7rem;
    color: #4b5563;
    font-variant-numeric: tabular-nums;
  }

  .valuation-table {
    width: 100%;
    border-collapse: collapse;
    table-layout: fixed;
  }

  .valuation-table th,
  .valuation-table td {
    padding: 0.25rem 0.35rem;
    text-align: left;
    vertical-align: top;
    border-bottom: 1px solid #d1d5db;
    overflow-wrap: anywhere;
  }

  .valuation-table thead th {
    font-size: 0.65rem;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.03em;
    color: #374151;
    border-bottom: 1px solid #6b7280;
  }

  .col-title {
    width: 30%;
  }

  .col-isbn {
    width: 15%;
  }

  .col-format {
    width: 9%;
  }

  .col-condition {
    width: 10%;
  }

  .col-call {
    width: 13%;
  }

  .col-verified {
    width: 10%;
  }

  .col-value {
    width: 13%;
    text-align: right !important;
    font-variant-numeric: tabular-nums;
  }

  .mono {
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 0.65rem;
    font-variant-numeric: tabular-nums;
  }

  .copy-title {
    font-weight: 600;
    color: #111827;
  }

  .copy-author {
    font-size: 0.68rem;
    color: #374151;
  }

  .copy-value {
    font-weight: 600;
    color: #111827;
  }

  .copy-value-tag {
    display: block;
    font-size: 0.6rem;
    color: #4b5563;
  }

  [data-print-valuation-row],
  [data-print-valuation-subtotal] {
    break-inside: avoid;
    page-break-inside: avoid;
  }

  .subtotal-label {
    text-align: right !important;
    font-weight: 600;
    color: #1f2937;
    background: #f9fafb;
    border-bottom: 1px solid #9ca3af;
  }

  .subtotal-values {
    font-weight: 700;
    color: #111827;
    background: #f9fafb;
    border-bottom: 1px solid #9ca3af;
  }

  .subtotal-amount {
    display: block;
  }

  .valuation-grand-total {
    margin-top: 0.75rem;
    border-top: 2px solid #111827;
    padding-top: 0.5rem;
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 1rem;
    break-inside: avoid;
    page-break-inside: avoid;
  }

  .grand-total-label {
    font-size: 0.85rem;
    font-weight: 700;
    color: #111827;
  }

  .grand-total-values {
    display: flex;
    flex-wrap: wrap;
    justify-content: flex-end;
    gap: 0.5rem;
    font-size: 0.85rem;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    color: #111827;
  }

  .grand-total-amount {
    border: 1px solid #111827;
    border-radius: 3px;
    padding: 0.1rem 0.45rem;
  }
</style>
