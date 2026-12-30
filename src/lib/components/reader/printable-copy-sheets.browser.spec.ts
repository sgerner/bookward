import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("PrintableValuationSheet and PrintableCopyLabelsSheet print isolation in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_printable_copy_sheets_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_PrintableCopySheetsHost.svelte": `
          <script lang="ts">
            import BookSpendingSection from "./BookSpendingSection.svelte";
            import type { PrintableCopySourceItem } from "#lib/printable-copy-sheets.js";

            const readItems: PrintableCopySourceItem[] = [
              {
                id: 1,
                title: "The Left Hand of Darkness",
                author: "Ursula K. Le Guin",
                isbn: "9780441478125",
                owned: true,
                book_format: "print",
                active_loan: {
                  id: 7,
                  candidate_id: null,
                  read_id: 1,
                  direction: "lent",
                  counterparty: "Secret Borrower",
                  loaned_at: "2026-02-01",
                  due_at: "2026-03-01",
                  returned_at: null,
                  note: "Private loan note",
                },
                copies: [
                  {
                    id: 11,
                    candidate_id: null,
                    read_id: 1,
                    is_primary: true,
                    book_format: "print",
                    isbn: "9780441478125",
                    shelf_location: "Living Room",
                    ddc: "813.54",
                    lcc: null,
                    call_number: "SF LEG 1969",
                    acquisition_source: "Powell's",
                    acquired_at: "2026-01-10",
                    purchase_price: "$18.50",
                    replacement_value: "$45.00",
                    copy_condition: "fine",
                    inventory_status: "present",
                    last_verified_at: "2026-05-12",
                    disposition_status: null,
                    deaccessioned_at: null,
                    disposal_proceeds: null,
                    note: "Private copy note",
                    created_at: "2026-01-10T00:00:00Z",
                    updated_at: "2026-01-10T00:00:00Z",
                  },
                  {
                    id: 12,
                    candidate_id: null,
                    read_id: 1,
                    is_primary: false,
                    book_format: "print",
                    isbn: "9780441478125",
                    shelf_location: "Living Room",
                    ddc: null,
                    lcc: null,
                    call_number: null,
                    acquisition_source: "Powell's",
                    acquired_at: "2025-01-10",
                    purchase_price: "$12.00",
                    replacement_value: "$25.00",
                    copy_condition: "worn",
                    inventory_status: null,
                    last_verified_at: null,
                    disposition_status: "sold",
                    deaccessioned_at: "2026-03-01",
                    disposal_proceeds: "$10.00",
                    note: "",
                    created_at: "2025-01-10T00:00:00Z",
                    updated_at: "2026-03-01T00:00:00Z",
                  },
                ],
              },
              {
                id: 2,
                title: "Piranesi",
                author: "Susanna Clarke",
                isbn: "9781635575637",
                owned: true,
                book_format: "print",
                shelf_location: "Study",
                ddc: "823.92",
                purchase_price: "20 EUR",
                copy_condition: "good",
                last_verified_at: "2026-06-01",
              },
            ];

            const shortlistBooksAll: PrintableCopySourceItem[] = [
              {
                id: 501,
                title: "The Fifth Season",
                author: "N. K. Jemisin",
                isbn13: "9780316229296",
                owned: true,
                book_format: "print",
                shelf_location: null,
                purchase_price: "$19.50",
                copy_condition: "worn",
              },
            ];

            let shortlistLoaded = $state(true);
            let shortlistCount = $state(1);

            (window as unknown as Record<string, unknown>).__setCopySheetShortlistState = (
              loaded: boolean,
              count: number,
            ) => {
              shortlistLoaded = loaded;
              shortlistCount = count;
            };
          </script>

          <div data-sticky-shell class="min-h-screen bg-surface-50-950 text-surface-950-50">
            <header class="border-b px-6 py-3">Bookward Header</header>
            <main id="main-content" class="mx-auto max-w-5xl p-6">
              <div data-sticky-toast-stack>Toast</div>
              <section aria-label="Read books">
                <div data-taste-summary>
                  <div
                    data-reading-wrap-up-section
                    data-reading-wrap-up-open="true"
                  >
                    <div data-reading-wrap-up-body>2026 Reading Wrap-Up</div>
                  </div>
                  <BookSpendingSection
                    {readItems}
                    shortlistBooks={shortlistLoaded ? shortlistBooksAll : []}
                    {shortlistCount}
                    {shortlistLoaded}
                    todayIsoDate="2026-12-19"
                    profileLabel="Jane's Library"
                  />
                </div>
              </section>
            </main>
            <nav aria-label="Mobile navigation">Mobile Nav</nav>
          </div>
        `,
        "src/lib/components/reader/__virtual_printable_copy_sheets_entry.ts": `
          import "../../../routes/layout.css";
          import { mount } from "svelte";
          import Host from "./__virtual_PrintableCopySheetsHost.svelte";

          let printCount = 0;
          window.print = () => {
            printCount += 1;
          };
          (window as unknown as Record<string, unknown>).__copySheetsHarness = {
            getPrintCount: () => printCount,
          };

          const target = document.createElement("div");
          document.body.appendChild(target);
          mount(Host, { target });
        `,
      },
    });

    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  async function waitForExpr(expr: string, timeoutMs = 4000) {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      const ok = await session.evaluate<boolean>(`Boolean(${expr})`);
      if (ok) return;
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
    throw new Error(`Timed out waiting for: ${expr}`);
  }

  it("isolates valuation schedule under @media print, matches replacement totals, omits private loan info, and restores on afterprint", async () => {
    await waitForExpr(`Boolean(document.querySelector('[data-book-spending-toggle]'))`);

    // 1. When inactive, Reading Wrap-Up stays visible under @media print and copy sheets stay hidden
    await session.send("Emulation.setEmulatedMedia", { media: "print" });
    const inactivePrint = await session.evaluate<{
      wrapUpDisplay: string;
      valuationDisplay: string;
      labelsDisplay: string;
      spendingDisplay: string;
      valuationText: string;
      labelsText: string;
      printHeadingCount: number;
    }>(`(() => ({
      wrapUpDisplay: getComputedStyle(document.querySelector('[data-reading-wrap-up-body]')).display,
      valuationDisplay: getComputedStyle(document.querySelector('[data-print-valuation-sheet]')).display,
      labelsDisplay: getComputedStyle(document.querySelector('[data-print-copy-labels-sheet]')).display,
      spendingDisplay: getComputedStyle(document.querySelector('[data-book-spending-section]')).display,
      valuationText: document.querySelector('[data-print-valuation-sheet]')?.textContent?.trim() ?? '',
      labelsText: document.querySelector('[data-print-copy-labels-sheet]')?.textContent?.trim() ?? '',
      printHeadingCount: document.querySelectorAll('[data-print-copy-sheet] h2').length,
    }))()`);
    expect(inactivePrint.wrapUpDisplay).not.toBe("none");
    expect(inactivePrint.valuationDisplay).toBe("none");
    expect(inactivePrint.labelsDisplay).toBe("none");
    expect(inactivePrint.spendingDisplay).toBe("none");
    expect(inactivePrint.valuationText).toBe("");
    expect(inactivePrint.labelsText).toBe("");
    expect(inactivePrint.printHeadingCount).toBe(0);
    await session.send("Emulation.setEmulatedMedia", { media: "screen" });

    // 2. Open BookSpendingSection and read Active replacement value card totals
    await session.evaluate(`document.querySelector('[data-book-spending-toggle]').click()`);
    await waitForExpr(`Boolean(document.querySelector('[data-print-valuation-btn]'))`);

    const cardTotals = await session.evaluate<{
      usd: string;
      eur: string;
    }>(`(() => ({
      usd: document.querySelector('[data-replacement-currency="USD"]')?.textContent?.trim() ?? '',
      eur: document.querySelector('[data-replacement-currency="EUR"]')?.textContent?.trim() ?? '',
    }))()`);
    expect(cardTotals.usd).toBe("$64.50");
    expect(cardTotals.eur).toBe("€20.00");

    // 3. Click Print valuation schedule
    await session.evaluate(`document.querySelector('[data-print-valuation-btn]').click()`);
    await waitForExpr(
      `window.__copySheetsHarness.getPrintCount() === 1 && document.querySelector('[data-print-valuation-sheet]')?.getAttribute('data-print-copy-sheet-active') === 'true'`,
    );

    await session.send("Emulation.setEmulatedMedia", { media: "print" });
    const valuationPrint = await session.evaluate<{
      headerDisplay: string;
      navDisplay: string;
      toastDisplay: string;
      wrapUpDisplay: string;
      spendingDisplay: string;
      labelsDisplay: string;
      valuationDisplay: string;
      rowCount: number;
      rowBreakInside: string;
      shelfHeadings: string[];
      grandUsd: string;
      grandEur: string;
      sheetText: string;
    }>(`(() => ({
      headerDisplay: getComputedStyle(document.querySelector('[data-sticky-shell] > header')).display,
      navDisplay: getComputedStyle(document.querySelector('[data-sticky-shell] > nav')).display,
      toastDisplay: getComputedStyle(document.querySelector('[data-sticky-toast-stack]')).display,
      wrapUpDisplay: getComputedStyle(document.querySelector('[data-reading-wrap-up-section]')).display,
      spendingDisplay: getComputedStyle(document.querySelector('[data-book-spending-section]')).display,
      labelsDisplay: getComputedStyle(document.querySelector('[data-print-copy-labels-sheet]')).display,
      valuationDisplay: getComputedStyle(document.querySelector('[data-print-valuation-sheet]')).display,
      rowCount: document.querySelectorAll('[data-print-valuation-row]').length,
      rowBreakInside: getComputedStyle(document.querySelector('[data-print-valuation-row]')).breakInside,
      shelfHeadings: Array.from(document.querySelectorAll('[data-print-valuation-shelf-heading]')).map((el) => el.textContent?.trim() ?? ''),
      grandUsd: document.querySelector('[data-print-valuation-grand-currency="USD"]')?.textContent?.trim() ?? '',
      grandEur: document.querySelector('[data-print-valuation-grand-currency="EUR"]')?.textContent?.trim() ?? '',
      sheetText: document.querySelector('[data-print-valuation-sheet]')?.textContent ?? '',
    }))()`);

    expect(valuationPrint.headerDisplay).toBe("none");
    expect(valuationPrint.navDisplay).toBe("none");
    expect(valuationPrint.toastDisplay).toBe("none");
    expect(valuationPrint.wrapUpDisplay).toBe("none");
    expect(valuationPrint.spendingDisplay).toBe("none");
    expect(valuationPrint.labelsDisplay).toBe("none");
    expect(valuationPrint.valuationDisplay).toBe("block");
    expect(valuationPrint.rowCount).toBe(3);
    expect(valuationPrint.rowBreakInside).toBe("avoid");
    expect(valuationPrint.shelfHeadings).toEqual([
      "Living Room",
      "Study",
      "Unassigned",
    ]);
    expect(valuationPrint.grandUsd).toBe(cardTotals.usd);
    expect(valuationPrint.grandEur).toBe(cardTotals.eur);
    expect(valuationPrint.sheetText).toContain("Fine");
    expect(valuationPrint.sheetText).toContain("Good");
    expect(valuationPrint.sheetText).toContain("Worn");
    expect(valuationPrint.sheetText).toContain("SF LEG 1969");
    expect(valuationPrint.sheetText).toContain("2026-05-12");
    expect(valuationPrint.sheetText).not.toContain("Secret Borrower");
    expect(valuationPrint.sheetText).not.toContain("Private loan note");
    expect(valuationPrint.sheetText).not.toContain("Private copy note");

    // 4. afterprint clears active state and restores screen/wrap-up behavior
    await session.evaluate(`window.dispatchEvent(new Event('afterprint'))`);
    await waitForExpr(
      `document.querySelector('[data-print-valuation-sheet]')?.getAttribute('data-print-copy-sheet-active') === 'false'`,
    );
    const restored = await session.evaluate<{
      valuationDisplay: string;
      wrapUpDisplay: string;
    }>(`(() => ({
      valuationDisplay: getComputedStyle(document.querySelector('[data-print-valuation-sheet]')).display,
      wrapUpDisplay: getComputedStyle(document.querySelector('[data-reading-wrap-up-body]')).display,
    }))()`);
    expect(restored.valuationDisplay).toBe("none");
    expect(restored.wrapUpDisplay).not.toBe("none");
    await session.send("Emulation.setEmulatedMedia", { media: "screen" });
  });

  it("shows unloaded shortlist header note on valuation schedule when shortlist is not loaded", async () => {
    await session.evaluate(`window.__setCopySheetShortlistState(false, 5)`);
    await session.evaluate(`document.querySelector('[data-print-valuation-btn]').click()`);
    await waitForExpr(`Boolean(document.querySelector('[data-print-valuation-unloaded-note]'))`);

    const noteText = await session.evaluate<string>(
      `(document.querySelector('[data-print-valuation-unloaded-note]')?.textContent ?? '').replace(/\\s+/g, ' ').trim()`,
    );
    expect(noteText).toContain("5 saved books are not loaded yet");
    expect(noteText).toContain("Open Shortlist");

    // Restore loaded shortlist state and close print mode
    await session.evaluate(`window.__setCopySheetShortlistState(true, 1)`);
    await waitForExpr(`!document.querySelector('[data-print-valuation-unloaded-note]')`);
    await session.evaluate(`window.dispatchEvent(new Event('afterprint'))`);
    await waitForExpr(
      `document.querySelector('[data-print-valuation-sheet]')?.getAttribute('data-print-copy-sheet-active') === 'false'`,
    );
  });

  it("renders spine and ex-libris copy labels with configurable columns, start-position offset blanks, and print isolation", async () => {
    await session.evaluate(`document.querySelector('[data-copy-labels-toggle]').click()`);
    await waitForExpr(`Boolean(document.querySelector('[data-copy-labels-options]'))`);

    // Configure 4 columns and start position 4 (3 leading blanks), spine mode
    await session.evaluate(`(() => {
      const cols = document.querySelector('[data-copy-labels-columns]');
      if (cols instanceof HTMLSelectElement) {
        cols.value = '4';
        cols.dispatchEvent(new Event('change', { bubbles: true }));
      }
      const start = document.querySelector('[data-copy-labels-start-position]');
      if (start instanceof HTMLInputElement) {
        start.value = '4';
        start.dispatchEvent(new Event('input', { bubbles: true }));
      }
    })()`);

    await session.evaluate(`document.querySelector('[data-print-copy-labels-btn]').click()`);
    await waitForExpr(
      `document.querySelector('[data-print-copy-labels-sheet]')?.getAttribute('data-print-copy-sheet-active') === 'true' && document.querySelectorAll('[data-print-label-cell="blank"]').length === 3`,
    );

    await session.send("Emulation.setEmulatedMedia", { media: "print" });
    const spinePrint = await session.evaluate<{
      labelsDisplay: string;
      valuationDisplay: string;
      wrapUpDisplay: string;
      spendingDisplay: string;
      blankCount: number;
      spineCount: number;
      columnsAttr: string | null;
      cellBreakInside: string;
      sheetText: string;
    }>(`(() => ({
      labelsDisplay: getComputedStyle(document.querySelector('[data-print-copy-labels-sheet]')).display,
      valuationDisplay: getComputedStyle(document.querySelector('[data-print-valuation-sheet]')).display,
      wrapUpDisplay: getComputedStyle(document.querySelector('[data-reading-wrap-up-section]')).display,
      spendingDisplay: getComputedStyle(document.querySelector('[data-book-spending-section]')).display,
      blankCount: document.querySelectorAll('[data-print-label-cell="blank"]').length,
      spineCount: document.querySelectorAll('[data-print-label-cell="spine"]').length,
      columnsAttr: document.querySelector('[data-print-copy-labels-sheet]')?.getAttribute('data-print-labels-columns') ?? null,
      cellBreakInside: getComputedStyle(document.querySelector('[data-print-label-cell="spine"]')).breakInside,
      sheetText: document.querySelector('[data-print-copy-labels-sheet]')?.textContent ?? '',
    }))()`);

    expect(spinePrint.labelsDisplay).toBe("block");
    expect(spinePrint.valuationDisplay).toBe("none");
    expect(spinePrint.wrapUpDisplay).toBe("none");
    expect(spinePrint.spendingDisplay).toBe("none");
    expect(spinePrint.blankCount).toBe(3);
    expect(spinePrint.spineCount).toBe(3);
    expect(spinePrint.columnsAttr).toBe("4");
    expect(spinePrint.cellBreakInside).toBe("avoid");
    expect(spinePrint.sheetText).toContain("SF LEG 1969");
    expect(spinePrint.sheetText).toContain("823.92");
    expect(spinePrint.sheetText).toContain("JEM");
    expect(spinePrint.sheetText).not.toContain("Secret Borrower");
    expect(spinePrint.sheetText).not.toContain("Private loan note");

    // afterprint restores screen state
    await session.evaluate(`window.dispatchEvent(new Event('afterprint'))`);
    await waitForExpr(
      `document.querySelector('[data-print-copy-labels-sheet]')?.getAttribute('data-print-copy-sheet-active') === 'false'`,
    );
    await session.send("Emulation.setEmulatedMedia", { media: "screen" });

    // Switch to ex-libris mode with start position 2 (1 blank cell)
    await session.evaluate(`(() => {
      const style = document.querySelector('[data-copy-labels-style]');
      if (style instanceof HTMLSelectElement) {
        style.value = 'ex-libris';
        style.dispatchEvent(new Event('change', { bubbles: true }));
      }
      const start = document.querySelector('[data-copy-labels-start-position]');
      if (start instanceof HTMLInputElement) {
        start.value = '2';
        start.dispatchEvent(new Event('input', { bubbles: true }));
      }
    })()`);
    await session.evaluate(`document.querySelector('[data-print-copy-labels-btn]').click()`);
    await waitForExpr(
      `document.querySelector('[data-print-copy-labels-sheet]')?.getAttribute('data-print-copy-sheet-active') === 'true' && document.querySelectorAll('[data-print-label-cell="ex-libris"]').length === 3 && document.querySelectorAll('[data-print-label-cell="blank"]').length === 1`,
    );

    const exLibris = await session.evaluate<{
      styleAttr: string | null;
      sheetText: string;
    }>(`(() => ({
      styleAttr: document.querySelector('[data-print-copy-labels-sheet]')?.getAttribute('data-print-labels-style') ?? null,
      sheetText: document.querySelector('[data-print-copy-labels-sheet]')?.textContent ?? '',
    }))()`);

    expect(exLibris.styleAttr).toBe("ex-libris");
    expect(exLibris.sheetText).toContain("EX LIBRIS");
    expect(exLibris.sheetText).toContain("Jane's Library");
    expect(exLibris.sheetText).toContain("Living Room");
    expect(exLibris.sheetText).toContain("Piranesi");
    expect(exLibris.sheetText).not.toContain("Secret Borrower");

    await session.evaluate(`window.dispatchEvent(new Event('afterprint'))`);
    await waitForExpr(
      `document.querySelector('[data-print-copy-labels-sheet]')?.getAttribute('data-print-copy-sheet-active') === 'false'`,
    );
  });
});
