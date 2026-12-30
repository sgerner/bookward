<script lang="ts">
  import { formatChecklistPrintDate } from "#lib/printable-checklist.js";
  import {
    buildCopyLabelCells,
    DEFAULT_COPY_LABEL_COLUMNS,
    DEFAULT_COPY_LABEL_START_POSITION,
    normalizeCopyLabelColumns,
    normalizeCopyLabelStartPosition,
    type CopyLabelStyle,
    type PrintableCopyRecord,
  } from "#lib/printable-copy-sheets.js";

  type Props = {
    active: boolean;
    copies: readonly PrintableCopyRecord[];
    style?: CopyLabelStyle;
    columns?: number;
    startPosition?: number;
    profileLabel?: string;
    unloadedShortlist?: boolean;
    unloadedShortlistCount?: number;
    printedDate?: string;
  };

  let {
    active,
    copies,
    style = "spine",
    columns = DEFAULT_COPY_LABEL_COLUMNS,
    startPosition = DEFAULT_COPY_LABEL_START_POSITION,
    profileLabel = "Bookward Library",
    unloadedShortlist = false,
    unloadedShortlistCount = 0,
    printedDate = "",
  }: Props = $props();

  const resolvedColumns = $derived(normalizeCopyLabelColumns(columns));
  const resolvedStartPosition = $derived(
    normalizeCopyLabelStartPosition(startPosition),
  );
  const resolvedDate = $derived(
    printedDate.trim() || formatChecklistPrintDate(),
  );
  const resolvedProfileLabel = $derived(
    profileLabel.trim() || "Bookward Library",
  );
  const cells = $derived(
    active ? buildCopyLabelCells(copies, resolvedStartPosition) : [],
  );
  const modeHeading = $derived(
    style === "ex-libris" ? "Ex-Libris Bookplates" : "Call-Number Spine Labels",
  );
</script>

<section
  data-print-copy-sheet="labels"
  data-print-copy-labels-sheet
  data-print-copy-sheet-active={active ? "true" : "false"}
  data-print-labels-style={style}
  data-print-labels-columns={resolvedColumns}
  data-print-labels-start-position={resolvedStartPosition}
  aria-label={`${modeHeading} printable sheet`}
  class="hidden text-neutral-950"
>
  {#if active}
  <header data-print-labels-header class="labels-header">
    <div class="labels-header-row">
      <h2 data-print-labels-heading class="labels-heading">{modeHeading}</h2>
      <p data-print-labels-meta class="labels-meta">
        Printed {resolvedDate} · {copies.length.toLocaleString("en-US")}
        {copies.length === 1 ? "label" : "labels"} · {resolvedColumns} cols
        {#if resolvedStartPosition > 1}
          · Start #{resolvedStartPosition}
        {/if}
      </p>
    </div>
    {#if unloadedShortlist}
      <p data-print-labels-unloaded-note class="labels-unloaded-note">
        Note: {unloadedShortlistCount > 0
          ? `${unloadedShortlistCount.toLocaleString("en-US")} saved ${unloadedShortlistCount === 1 ? "book is" : "books are"}`
          : "Saved shortlist books are"} not loaded yet and are omitted. Open
        Shortlist to include unloaded shortlist copies.
      </p>
    {/if}
  </header>

  {#if copies.length > 0}
    <div
      data-print-labels-grid
      class="labels-grid"
      style={`grid-template-columns: repeat(${resolvedColumns}, minmax(0, 1fr));`}
    >
      {#each cells as cell (cell.key)}
        {#if cell.kind === "blank"}
          <div
            data-print-label-cell="blank"
            data-print-label-position={cell.position}
            aria-hidden="true"
            class="label-cell label-cell-blank"
          ></div>
        {:else if style === "ex-libris"}
          <article
            data-print-label-cell="ex-libris"
            data-print-label-position={cell.position}
            class="label-cell label-cell-ex-libris"
          >
            <div class="ex-libris-banner">EX LIBRIS</div>
            <div data-print-label-profile class="ex-libris-owner">
              {resolvedProfileLabel}
            </div>
            <div data-print-label-title class="ex-libris-title">
              {cell.copy.title}
            </div>
            {#if cell.copy.author}
              <div data-print-label-author class="ex-libris-author">
                {cell.copy.author}
              </div>
            {/if}
            {#if cell.copy.shelfLocation}
              <div data-print-label-shelf class="ex-libris-shelf">
                Shelf: {cell.copy.shelfLocation}
              </div>
            {/if}
          </article>
        {:else}
          <article
            data-print-label-cell="spine"
            data-print-label-position={cell.position}
            class="label-cell label-cell-spine"
          >
            <div class="spine-code-block">
              <div data-print-label-code class="spine-primary-code">
                {cell.spine.primaryCode}
              </div>
              {#if cell.spine.secondaryCode}
                <div data-print-label-cutter class="spine-secondary-code">
                  {cell.spine.secondaryCode}
                </div>
              {/if}
            </div>
            <div class="spine-book-block">
              <div data-print-label-title class="spine-title">
                {cell.spine.title}
              </div>
              {#if cell.spine.author}
                <div data-print-label-author class="spine-author">
                  {cell.spine.author}
                </div>
              {/if}
            </div>
          </article>
        {/if}
      {/each}
    </div>
  {/if}
  {/if}
</section>

<style>
  [data-print-copy-labels-sheet] {
    display: none;
    color: #111827;
    background: #ffffff;
    font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  }

  .labels-header {
    margin-bottom: 0.625rem;
    border-bottom: 1.5px solid #111827;
    padding-bottom: 0.375rem;
  }

  .labels-header-row {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 1rem;
  }

  .labels-heading {
    margin: 0;
    font-size: 0.95rem;
    font-weight: 700;
    color: #111827;
  }

  .labels-meta {
    margin: 0;
    flex-shrink: 0;
    font-size: 0.7rem;
    color: #374151;
    font-variant-numeric: tabular-nums;
  }

  .labels-unloaded-note {
    margin: 0.3rem 0 0;
    font-size: 0.68rem;
    color: #374151;
  }

  .labels-grid {
    display: grid;
    gap: 0.35rem;
  }

  .label-cell {
    box-sizing: border-box;
    min-height: 1.15in;
    border: 1px dashed #9ca3af;
    border-radius: 3px;
    padding: 0.4rem 0.45rem;
    background: #ffffff;
    break-inside: avoid;
    page-break-inside: avoid;
    overflow: hidden;
  }

  .label-cell-blank {
    border-color: transparent;
    background: transparent;
  }

  .label-cell-spine {
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    gap: 0.25rem;
  }

  .spine-code-block {
    border-bottom: 1px solid #d1d5db;
    padding-bottom: 0.2rem;
  }

  .spine-primary-code {
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 0.95rem;
    font-weight: 700;
    line-height: 1.15;
    color: #111827;
    overflow-wrap: anywhere;
  }

  .spine-secondary-code {
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 0.8rem;
    font-weight: 600;
    line-height: 1.15;
    color: #374151;
  }

  .spine-book-block {
    min-width: 0;
  }

  .spine-title {
    font-size: 0.72rem;
    font-weight: 600;
    line-height: 1.2;
    color: #111827;
    overflow-wrap: anywhere;
  }

  .spine-author {
    margin-top: 0.1rem;
    font-size: 0.65rem;
    line-height: 1.2;
    color: #4b5563;
    overflow-wrap: anywhere;
  }

  .label-cell-ex-libris {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    text-align: center;
    gap: 0.18rem;
    border: 1.5px double #374151;
    padding: 0.45rem 0.5rem;
  }

  .ex-libris-banner {
    font-family: Georgia, "Times New Roman", serif;
    font-size: 0.62rem;
    font-weight: 700;
    letter-spacing: 0.16em;
    color: #374151;
  }

  .ex-libris-owner {
    font-family: Georgia, "Times New Roman", serif;
    font-size: 0.82rem;
    font-weight: 700;
    color: #111827;
    border-bottom: 1px solid #d1d5db;
    padding-bottom: 0.15rem;
    width: 100%;
  }

  .ex-libris-title {
    margin-top: 0.1rem;
    font-size: 0.74rem;
    font-weight: 600;
    line-height: 1.2;
    color: #111827;
    overflow-wrap: anywhere;
  }

  .ex-libris-author {
    font-size: 0.66rem;
    font-style: italic;
    color: #374151;
    overflow-wrap: anywhere;
  }

  .ex-libris-shelf {
    margin-top: 0.1rem;
    font-size: 0.62rem;
    color: #4b5563;
  }
</style>
