import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("BookCompareModal in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_compare_modal_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_CompareModalHost.svelte": `
          <script lang="ts">
            import { tick } from "svelte";
            import BookCompareModal from "./BookCompareModal.svelte";
            import {
              MIN_COMPARE_BOOKS,
              type ComparableBook,
            } from "#lib/book-compare.js";

            const catalog: ComparableBook[] = [
              {
                id: 101,
                title: "Piranesi",
                author: "Susanna Clarke",
                cover_url: "",
                score: 94.2,
                explanation: ["Matches your 5-star fantasy reads", "High prose affinity"],
                reason: "",
                page_count: 272,
                audio_minutes: 418,
                book_format: "audiobook",
                genres: ["Fantasy", "Mystery"],
                moods: ["mysterious", "reflective"],
                pace: "medium",
                series_label: null,
                series_name: null,
                series_volume: null,
                is_standalone: true,
                series_continuation: false,
                series_context: null,
                content_warnings: "Isolation, memory loss",
                matched_content_warnings: ["Isolation"],
                owned: true,
                active_loan: {
                  direction: "borrowed",
                  counterparty: "City Library",
                  loaned_at: "2026-12-10",
                  due_at: "2026-12-23",
                  note: "",
                },
                recommended_by: "Alex",
                shortlist_position: 2,
              },
              {
                id: 102,
                title: "Sparse Finalist",
                author: "Jordan Lee",
                cover_url: "",
                score: null,
                explanation: [],
                reason: "",
                page_count: null,
                audio_minutes: null,
                book_format: null,
                genres: [],
                moods: [],
                pace: null,
                series_label: null,
                series_name: null,
                series_volume: null,
                is_standalone: false,
                series_continuation: false,
                series_context: null,
                content_warnings: null,
                matched_content_warnings: [],
                owned: false,
                active_loan: null,
                recommended_by: null,
                shortlist_position: 1,
              },
              {
                id: 103,
                title: "Alecto the Ninth",
                author: "Tamsyn Muir",
                cover_url: "",
                score: 89,
                explanation: ["Next in a series you loved"],
                reason: "",
                page_count: 512,
                audio_minutes: null,
                book_format: "print",
                genres: ["Sci-Fi", "Fantasy"],
                moods: ["dark", "tense"],
                pace: "fast",
                series_label: "The Locked Tomb #4",
                series_name: "The Locked Tomb",
                series_volume: "4",
                is_standalone: false,
                series_continuation: true,
                series_context: "You read #1-#3",
                content_warnings: null,
                matched_content_warnings: [],
                owned: true,
                active_loan: null,
                recommended_by: "Book club",
                shortlist_position: 3,
              },
              {
                id: 104,
                title: "The Left Hand of Darkness",
                author: "Ursula K. Le Guin",
                cover_url: "",
                score: 86,
                explanation: ["Classic speculative fiction"],
                reason: "",
                page_count: 304,
                audio_minutes: 560,
                book_format: "ebook",
                genres: ["Sci-Fi"],
                moods: ["challenging", "reflective"],
                pace: "slow",
                series_label: "Hainish Cycle #4",
                series_name: "Hainish Cycle",
                series_volume: "4",
                is_standalone: false,
                series_continuation: false,
                series_context: null,
                content_warnings: null,
                matched_content_warnings: [],
                owned: false,
                active_loan: null,
                recommended_by: null,
                shortlist_position: 4,
              },
            ];

            let open = $state(false);
            let comparedIds = $state<number[]>([101, 102]);
            let opener = $state<Element | null>(null);
            let fallbackBtnEl = $state<HTMLButtonElement | null>(null);
            let moveToTopCalls = $state<number[]>([]);
            let markReadCalls = $state<number[]>([]);
            let removedCalls = $state<number[]>([]);
            let closeCount = $state(0);

            const books = $derived(
              catalog.filter((book) => comparedIds.includes(book.id)),
            );
            const positionsById = $derived(
              new Map(
                catalog.map((book, idx) => [
                  book.id,
                  book.shortlist_position ?? idx + 1,
                ]),
              ),
            );

            function openWithIds(ids: number[], el: Element | null) {
              comparedIds = ids;
              opener = el;
              open = true;
            }

            function handleClose() {
              open = false;
              closeCount += 1;
            }

            function handleRemove(bookId: number) {
              removedCalls = [...removedCalls, bookId];
              const next = comparedIds.filter((id) => id !== bookId);
              if (next.length < MIN_COMPARE_BOOKS) {
                open = false;
                comparedIds = [];
                void tick().then(() => {
                  fallbackBtnEl?.focus({ preventScroll: true });
                });
                return;
              }
              comparedIds = next;
            }

            const win = window as unknown as Record<string, unknown>;
            win.__getCompareHostState = () => ({
              open,
              comparedIds: [...comparedIds],
              moveToTopCalls: [...moveToTopCalls],
              markReadCalls: [...markReadCalls],
              removedCalls: [...removedCalls],
              closeCount,
            });
            win.__resetCompareHostCalls = () => {
              moveToTopCalls = [];
              markReadCalls = [];
              removedCalls = [];
              closeCount = 0;
            };
          </script>

          <main>
            <div data-shortlist-bulk-bar>
              <button
                bind:this={fallbackBtnEl}
                type="button"
                id="bulk-fallback"
              >
                Bulk toolbar fallback
              </button>
              <button
                type="button"
                id="open-compare-2"
                onclick={(e) => openWithIds([101, 102], e.currentTarget)}
              >
                Compare (2)
              </button>
              <button
                type="button"
                id="open-compare-3"
                onclick={(e) => openWithIds([101, 102, 103], e.currentTarget)}
              >
                Compare (3)
              </button>
              <button
                type="button"
                id="open-compare-4"
                onclick={(e) => openWithIds([101, 102, 103, 104], e.currentTarget)}
              >
                Compare (4)
              </button>
            </div>

            <BookCompareModal
              {open}
              {books}
              shortlistPositionsById={positionsById}
              today="2026-12-21"
              {opener}
              fallback={() => fallbackBtnEl}
              onMoveToTop={(book) => {
                moveToTopCalls = [...moveToTopCalls, book.id];
              }}
              onMarkRead={(book) => {
                markReadCalls = [...markReadCalls, book.id];
                open = false;
              }}
              onRemoveBook={handleRemove}
              onClose={handleClose}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_compare_modal_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_CompareModalHost.svelte";

          mount(Host, { target: document.getElementById("app")! });
        `,
      },
    });
    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  it("renders side-by-side metadata, missing metadata fallbacks, and dismisses with Escape restoring focus", async () => {
    const result = await session.evaluate<{
      isModal: boolean;
      heading: string;
      columnCount: number;
      piranesiText: string;
      sparseText: string;
      sparseMoveDisabled: boolean;
      piranesiMoveDisabled: boolean;
      openAfterEscape: boolean;
      focusedIdAfterEscape: string | null;
    }>(`
      (async () => {
        window.__resetCompareHostCalls();
        const opener = document.getElementById('open-compare-2');
        opener.focus();
        opener.click();
        await new Promise((r) => setTimeout(r, 40));

        const dialog = document.querySelector('dialog[open]');
        const isModal = Boolean(dialog && dialog.matches(':modal'));
        const heading = document.getElementById('book-compare-modal-title')?.textContent?.trim() ?? '';
        const columns = document.querySelectorAll('[data-compare-book-column]');
        const piranesiCol = document.querySelector('[data-compare-book-column="101"]');
        const sparseCol = document.querySelector('[data-compare-book-column="102"]');
        const piranesiMoveBtn = document.querySelector('[data-compare-move-top="101"]');
        const sparseMoveBtn = document.querySelector('[data-compare-move-top="102"]');

        const piranesiText = piranesiCol?.textContent ?? '';
        const sparseText = sparseCol?.textContent ?? '';
        const piranesiMoveDisabled = Boolean(piranesiMoveBtn?.disabled);
        const sparseMoveDisabled = Boolean(sparseMoveBtn?.disabled);

        dialog.dispatchEvent(new Event('cancel', { cancelable: true }));
        await new Promise((r) => setTimeout(r, 40));

        const state = window.__getCompareHostState();
        return {
          isModal,
          heading,
          columnCount: columns.length,
          piranesiText,
          sparseText,
          sparseMoveDisabled,
          piranesiMoveDisabled,
          openAfterEscape: state.open,
          focusedIdAfterEscape: document.activeElement?.id ?? null,
        };
      })()
    `);

    expect(result.isModal).toBe(true);
    expect(result.heading).toBe("Compare 2 shortlisted books");
    expect(result.columnCount).toBe(2);

    expect(result.piranesiText).toContain("94 / 100");
    expect(result.piranesiText).toContain("Matches your 5-star fantasy reads");
    expect(result.piranesiText).toContain("272 pages");
    expect(result.piranesiText).toContain("6h 58m audio");
    expect(result.piranesiText).toContain("Audiobook");
    expect(result.piranesiText).toContain("Medium pace");
    expect(result.piranesiText).toContain("Mysterious");
    expect(result.piranesiText).toContain("Isolation");
    expect(result.piranesiText).toContain("Borrowed · City Library");
    expect(result.piranesiText).toContain("Due in 2d (2026-12-23)");
    expect(result.piranesiText).toContain("Alex");

    expect(result.sparseText).toContain("Not scored");
    expect(result.sparseText).toContain("No match notes yet");
    expect(result.sparseText).toContain("Length and format not listed");
    expect(result.sparseText).toContain("Moods and pace not set");
    expect(result.sparseText).toContain("No genres listed");
    expect(result.sparseText).toContain("None listed");
    expect(result.sparseText).toContain("Not owned");
    expect(result.sparseText).toContain("Not specified");

    expect(result.piranesiMoveDisabled).toBe(false);
    expect(result.sparseMoveDisabled).toBe(true);
    expect(result.openAfterEscape).toBe(false);
    expect(result.focusedIdAfterEscape).toBe("open-compare-2");
  });

  it("fires Move to #1, Mark Read, and remove-from-comparison callbacks and auto-closes below 2 books", async () => {
    const result = await session.evaluate<{
      initialColumns: number;
      afterFirstRemoveColumns: number;
      moveToTopCalls: number[];
      openAfterSecondRemove: boolean;
      focusedIdAfterAutoClose: string | null;
      markReadCalls: number[];
      openAfterMarkRead: boolean;
      closeFocusedAfterRemove: boolean;
    }>(`
      (async () => {
        window.__resetCompareHostCalls();
        document.getElementById('open-compare-3').click();
        await new Promise((r) => setTimeout(r, 40));

        const initialColumns = document.querySelectorAll('[data-compare-book-column]').length;

        document.querySelector('[data-compare-move-top="103"]').click();
        await new Promise((r) => setTimeout(r, 20));

        document.querySelector('[data-compare-remove="103"]').click();
        await new Promise((r) => setTimeout(r, 40));
        const afterFirstRemoveColumns = document.querySelectorAll('[data-compare-book-column]').length;
        const closeFocusedAfterRemove = document.activeElement?.hasAttribute('data-book-compare-close') ?? false;

        document.querySelector('[data-compare-remove="101"]').click();
        await new Promise((r) => setTimeout(r, 40));
        const afterSecondRemoveState = window.__getCompareHostState();
        const focusedIdAfterAutoClose = document.activeElement?.id ?? null;

        document.getElementById('open-compare-2').click();
        await new Promise((r) => setTimeout(r, 40));
        document.querySelector('[data-compare-mark-read="101"]').click();
        await new Promise((r) => setTimeout(r, 40));
        const afterMarkReadState = window.__getCompareHostState();

        return {
          initialColumns,
          afterFirstRemoveColumns,
          closeFocusedAfterRemove,
          moveToTopCalls: afterSecondRemoveState.moveToTopCalls,
          openAfterSecondRemove: afterSecondRemoveState.open,
          focusedIdAfterAutoClose,
          markReadCalls: afterMarkReadState.markReadCalls,
          openAfterMarkRead: afterMarkReadState.open,
        };
      })()
    `);

    expect(result.initialColumns).toBe(3);
    expect(result.afterFirstRemoveColumns).toBe(2);
    expect(result.closeFocusedAfterRemove).toBe(true);
    expect(result.moveToTopCalls).toEqual([103]);
    expect(result.openAfterSecondRemove).toBe(false);
    expect(result.focusedIdAfterAutoClose).toBe("bulk-fallback");
    expect(result.markReadCalls).toEqual([101]);
    expect(result.openAfterMarkRead).toBe(false);
  });

  it("supports 4 columns and horizontal scrolling inside the modal body on narrow viewports", async () => {
    await session.setViewport(390, 844);
    const result = await session.evaluate<{
      columnCount: number;
      scrollContainerScrollWidth: number;
      scrollContainerClientWidth: number;
      hasHorizontalScrollInsideModal: boolean;
    }>(`
      (async () => {
        document.getElementById('open-compare-4').click();
        await new Promise((r) => setTimeout(r, 40));

        const columnCount = document.querySelectorAll('[data-compare-book-column]').length;
        const scroller = document.querySelector('[data-book-compare-scroll]');
        const scrollContainerScrollWidth = scroller?.scrollWidth ?? 0;
        const scrollContainerClientWidth = scroller?.clientWidth ?? 0;

        document.querySelector('[data-book-compare-close]')?.click();
        await new Promise((r) => setTimeout(r, 30));

        return {
          columnCount,
          scrollContainerScrollWidth,
          scrollContainerClientWidth,
          hasHorizontalScrollInsideModal:
            scrollContainerScrollWidth > scrollContainerClientWidth,
        };
      })()
    `);

    expect(result.columnCount).toBe(4);
    expect(result.hasHorizontalScrollInsideModal).toBe(true);
  });
});
