import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("PrintableChecklistSheet Shortlist print isolation and wrap-up mutual exclusivity in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_printable_checklist_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_PrintableChecklistHost.svelte": `
          <script lang="ts">
            import { onDestroy, tick } from "svelte";
            import PrintableChecklistSheet from "./PrintableChecklistSheet.svelte";
            import StatusRegion from "../StatusRegion.svelte";
            import {
              buildShortlistChecklistItems,
              copyChecklistMarkdown,
              createChecklistPrintController,
              formatChecklistMarkdown,
              formatShortlistFilterSummary,
            } from "#lib/printable-checklist.js";
            import type { PageBook } from "#lib/server/recommendations.js";

            const books: PageBook[] = [
              {
                id: 1,
                recommendation_run_id: "run-1",
                title: "The Dispossessed",
                author: "Ursula K. Le Guin",
                cover_url: "",
                source_url: "",
                source_id: null,
                source_name: null,
                source_enabled: true,
                quality_status: null,
                published_on: "1974",
                published_kind: "year",
                first_publication_year: 1974,
                page_count: 387,
                genres: ["Science Fiction"],
                series_label: "Hainish Cycle #5",
                series_name: "Hainish Cycle",
                series_volume: "5",
                is_standalone: false,
                series_continuation: false,
                series_context: null,
                known_author: true,
                score: 96,
                metadata_confidence: 1,
                synopsis: "",
                explanation: [],
                reason: "",
                status: "saved",
                isbn13: "9780061054884",
                isbn10: "0061054887",
                note: "Ask for trade paperback",
                content_warnings: null,
                matched_content_warnings: [],
                tags: ["bookstore"],
                owned: false,
                book_format: "print",
                narrator: null,
                translator: null,
                audio_minutes: null,
                shelf_location: "Living room",
                acquisition_source: "Indie shop",
                acquired_at: "2026-01-01",
                purchase_price: "$19.99",
                recommended_by: "Sam",
                moods: [],
                pace: null,
                active_loan: {
                  id: 1,
                  candidate_id: 1,
                  read_id: null,
                  direction: "lent",
                  counterparty: "Secret Borrower",
                  loaned_at: "2026-02-01",
                  due_at: "2026-03-01",
                  returned_at: null,
                  note: "Private loan note",
                },
                saved_at: "2026-01-02",
                shortlist_position: 1,
                dnf_reason: null,
                affects_taste: null,
              },
              {
                id: 2,
                recommendation_run_id: "run-1",
                title: "Piranesi",
                author: "Susanna Clarke",
                cover_url: "",
                source_url: "",
                source_id: null,
                source_name: null,
                source_enabled: true,
                quality_status: null,
                published_on: "2020",
                published_kind: "year",
                first_publication_year: 2020,
                page_count: 272,
                genres: ["Fantasy"],
                series_label: null,
                series_name: null,
                series_volume: null,
                is_standalone: true,
                series_continuation: false,
                series_context: null,
                known_author: true,
                score: 94,
                metadata_confidence: 1,
                synopsis: "",
                explanation: [],
                reason: "",
                status: "saved",
                isbn13: "9781635575637",
                isbn10: "163557563X",
                note: "Already own hardcover",
                content_warnings: null,
                matched_content_warnings: [],
                tags: ["bookstore"],
                owned: true,
                book_format: "print",
                narrator: null,
                translator: null,
                audio_minutes: null,
                shelf_location: null,
                acquisition_source: null,
                acquired_at: null,
                purchase_price: "$25.00",
                recommended_by: null,
                moods: [],
                pace: null,
                active_loan: null,
                saved_at: "2026-01-03",
                shortlist_position: 2,
                dnf_reason: null,
                affects_taste: null,
              },
            ];

            let excludeOwned = $state(false);
            let includeNotes = $state(false);
            let printActive = $state(false);
            let wrapUpOpen = $state(true);
            let announcement = $state("");
            let announcementSeq = $state(0);

            const controller = createChecklistPrintController({
              setActive: (active) => {
                printActive = active;
              },
            });

            onDestroy(() => {
              controller.cleanup();
            });

            const items = $derived(
              buildShortlistChecklistItems(books, {
                excludeOwned,
                includeNotes,
              }),
            );

            const filterSummary = $derived(
              formatShortlistFilterSummary({
                sort: "score",
                tag: "bookstore",
                excludeOwned,
              }),
            );

            async function handlePrint() {
              if (items.length === 0) return;
              await controller.trigger(() => tick());
            }

            async function handleCopy() {
              if (items.length === 0) return;
              const markdown = formatChecklistMarkdown({
                heading: "Bookward Shortlist Checklist",
                filterSummary,
                items,
                includeNotes,
              });
              const res = await copyChecklistMarkdown(
                markdown,
                items.length,
                navigator.clipboard,
              );
              announcement = res.message;
              announcementSeq += 1;
            }
          </script>

          <div data-sticky-shell class="min-h-screen bg-surface-50-950 text-surface-950-50">
            <header class="border-b px-6 py-3">Bookward Header</header>
            <main id="main-content" class="mx-auto max-w-5xl p-6">
              <div data-sticky-toast-stack>Toast</div>
              <section data-shortlist-toolbar class="mb-4 flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  data-shortlist-print-checklist-btn
                  disabled={items.length === 0}
                  onclick={() => void handlePrint()}
                >
                  Print checklist
                </button>
                <button
                  type="button"
                  data-shortlist-copy-checklist-btn
                  disabled={items.length === 0}
                  onclick={() => void handleCopy()}
                >
                  Copy checklist
                </button>
                <label>
                  <input
                    type="checkbox"
                    data-shortlist-checklist-exclude-owned
                    bind:checked={excludeOwned}
                  />
                  Exclude owned books
                </label>
                <label>
                  <input
                    type="checkbox"
                    data-shortlist-checklist-include-notes
                    bind:checked={includeNotes}
                  />
                  Include personal notes
                </label>
              </section>

              <section data-shortlist-card-grid class="grid gap-3">
                <article>Shortlist Card Grid</article>
              </section>

              <section aria-label="Read books">
                <div data-taste-summary>
                  <div
                    data-reading-wrap-up-section
                    data-reading-wrap-up-open={wrapUpOpen ? "true" : "false"}
                  >
                    <div data-reading-wrap-up-body>2026 Reading Wrap-Up</div>
                  </div>
                </div>
              </section>

              <PrintableChecklistSheet
                active={printActive}
                source="shortlist"
                heading="Bookward Shortlist Checklist"
                {filterSummary}
                {items}
                {includeNotes}
              />

              <StatusRegion
                message={announcement}
                immediate={true}
                contextKey={\`checklist-\${announcementSeq}\`}
                announceOnMount={true}
              />
            </main>
            <nav aria-label="Mobile navigation">Mobile Nav</nav>
          </div>
        `,
        "src/lib/components/reader/__virtual_printable_checklist_entry.ts": `
          import "../../../routes/layout.css";
          import { mount } from "svelte";
          import Host from "./__virtual_PrintableChecklistHost.svelte";

          let printCount = 0;
          const copiedTexts: string[] = [];

          window.print = () => {
            printCount += 1;
          };
          Object.defineProperty(navigator, "clipboard", {
            configurable: true,
            value: {
              writeText: async (text: string) => {
                copiedTexts.push(text);
              },
            },
          });

          (window as unknown as Record<string, unknown>).__shortlistChecklistHarness = {
            getPrintCount: () => printCount,
            getCopiedTexts: () => [...copiedTexts],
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

  it("isolates Shortlist checklist under @media print, respects exclude-owned and personal-notes toggles, and preserves Reading Wrap-Up mutual exclusivity", async () => {
    await waitForExpr(`Boolean(document.querySelector('[data-shortlist-print-checklist-btn]'))`);

    // 1. When checklist is inactive and wrap-up is open, wrap-up stays visible and checklist stays hidden under @media print
    await session.send("Emulation.setEmulatedMedia", { media: "print" });
    const wrapUpOnly = await session.evaluate<{
      wrapUpDisplay: string;
      sheetDisplay: string;
    }>(`(() => ({
      wrapUpDisplay: getComputedStyle(document.querySelector('[data-reading-wrap-up-body]')).display,
      sheetDisplay: getComputedStyle(document.querySelector('[data-print-checklist-sheet]')).display,
    }))()`);
    expect(wrapUpOnly.wrapUpDisplay).not.toBe("none");
    expect(wrapUpOnly.sheetDisplay).toBe("none");
    await session.send("Emulation.setEmulatedMedia", { media: "screen" });

    // 2. Toggle Exclude owned books -> only unowned book remains
    await session.evaluate(`
      document.querySelector('[data-shortlist-checklist-exclude-owned]').click()
    `);
    await waitForExpr(`document.querySelectorAll('[data-print-checklist-row]').length === 1`);

    // 3. Click Print checklist -> activates checklist isolation, hides chrome + wrap-up + card grid, excludes private fields
    await session.evaluate(`
      document.querySelector('[data-shortlist-print-checklist-btn]').click()
    `);
    await waitForExpr(
      `window.__shortlistChecklistHarness.getPrintCount() === 1 && document.querySelector('[data-print-checklist-sheet]')?.getAttribute('data-print-checklist-active') === 'true'`,
    );

    await session.send("Emulation.setEmulatedMedia", { media: "print" });
    const checklistPrint = await session.evaluate<{
      headerDisplay: string;
      navDisplay: string;
      toastDisplay: string;
      toolbarDisplay: string;
      gridDisplay: string;
      wrapUpDisplay: string;
      sheetDisplay: string;
      rowCount: number;
      rowBreakInside: string;
      sheetText: string;
    }>(`(() => ({
      headerDisplay: getComputedStyle(document.querySelector('[data-sticky-shell] > header')).display,
      navDisplay: getComputedStyle(document.querySelector('[data-sticky-shell] > nav')).display,
      toastDisplay: getComputedStyle(document.querySelector('[data-sticky-toast-stack]')).display,
      toolbarDisplay: getComputedStyle(document.querySelector('[data-shortlist-toolbar]')).display,
      gridDisplay: getComputedStyle(document.querySelector('[data-shortlist-card-grid]')).display,
      wrapUpDisplay: getComputedStyle(document.querySelector('[data-reading-wrap-up-section]')).display,
      sheetDisplay: getComputedStyle(document.querySelector('[data-print-checklist-sheet]')).display,
      rowCount: document.querySelectorAll('[data-print-checklist-row]').length,
      rowBreakInside: getComputedStyle(document.querySelector('[data-print-checklist-row]')).breakInside,
      sheetText: document.querySelector('[data-print-checklist-sheet]')?.textContent ?? '',
    }))()`);

    expect(checklistPrint.headerDisplay).toBe("none");
    expect(checklistPrint.navDisplay).toBe("none");
    expect(checklistPrint.toastDisplay).toBe("none");
    expect(checklistPrint.toolbarDisplay).toBe("none");
    expect(checklistPrint.gridDisplay).toBe("none");
    expect(checklistPrint.wrapUpDisplay).toBe("none");
    expect(checklistPrint.sheetDisplay).toBe("block");
    expect(checklistPrint.rowCount).toBe(1);
    expect(checklistPrint.rowBreakInside).toBe("avoid");
    expect(checklistPrint.sheetText).toContain("The Dispossessed");
    expect(checklistPrint.sheetText).toContain("Hainish Cycle #5");
    expect(checklistPrint.sheetText).toContain("9780061054884");
    expect(checklistPrint.sheetText).toContain("Print");
    expect(checklistPrint.sheetText).not.toContain("Piranesi");
    expect(checklistPrint.sheetText).not.toContain("Ask for trade paperback");
    expect(checklistPrint.sheetText).not.toContain("$19.99");
    expect(checklistPrint.sheetText).not.toContain("Secret Borrower");
    expect(checklistPrint.sheetText).not.toContain("Indie shop");

    // 4. afterprint clears active state and restores Reading Wrap-Up print isolation
    await session.evaluate(`window.dispatchEvent(new Event('afterprint'))`);
    await waitForExpr(
      `document.querySelector('[data-print-checklist-sheet]')?.getAttribute('data-print-checklist-active') === 'false'`,
    );
    const restoredWrapUp = await session.evaluate<{
      wrapUpDisplay: string;
      sheetDisplay: string;
    }>(`(() => ({
      wrapUpDisplay: getComputedStyle(document.querySelector('[data-reading-wrap-up-body]')).display,
      sheetDisplay: getComputedStyle(document.querySelector('[data-print-checklist-sheet]')).display,
    }))()`);
    expect(restoredWrapUp.wrapUpDisplay).not.toBe("none");
    expect(restoredWrapUp.sheetDisplay).toBe("none");
    await session.send("Emulation.setEmulatedMedia", { media: "screen" });

    // 5. Enable Include personal notes and Copy checklist
    await session.evaluate(`
      document.querySelector('[data-shortlist-checklist-include-notes]').click();
      document.querySelector('[data-shortlist-copy-checklist-btn]').click();
    `);
    await waitForExpr(`window.__shortlistChecklistHarness.getCopiedTexts().length === 1`);
    const copied = await session.evaluate<{ text: string; statusText: string }>(`(() => ({
      text: window.__shortlistChecklistHarness.getCopiedTexts()[0] ?? '',
      statusText: document.querySelector('[role="status"]')?.textContent ?? '',
    }))()`);
    expect(copied.text).toContain(
      "- [ ] The Dispossessed - Ursula K. Le Guin (9780061054884) [Hainish Cycle #5 · Print]",
    );
    expect(copied.text).toContain("  - Note: Ask for trade paperback");
    expect(copied.text).not.toContain("$19.99");
    expect(copied.statusText).toContain("Copied 1 book as a Markdown checklist.");
  });
});
