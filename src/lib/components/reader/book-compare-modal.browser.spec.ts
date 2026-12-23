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
      includeTailwindAndLayoutCss: true,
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
            let pendingPosition = $state(false);
            let actionError = $state("");
            let actionErrorBookId = $state<number | null>(null);
            let statusAnnouncement = $state("");
            let statusAnnouncementSeq = $state(0);
            let showMarkRead = $state(true);
            let moveMode = $state<"immediate" | "deferred">("immediate");
            let positions = $state<Record<number, number>>({
              101: 2,
              102: 1,
              103: 3,
              104: 4,
            });
            let moveToTopCalls = $state<number[]>([]);
            let markReadCalls = $state<number[]>([]);
            let removedCalls = $state<number[]>([]);
            let closeCount = $state(0);
            let pendingMoveResolver:
              | ((outcome: "success" | "error", errorMessage?: string) => void)
              | null = null;

            const books = $derived(
              catalog
                .filter((book) => comparedIds.includes(book.id))
                .map((book) => ({
                  ...book,
                  shortlist_position:
                    positions[book.id] ?? book.shortlist_position,
                })),
            );
            const positionsById = $derived(
              new Map(
                catalog.map((book, idx) => [
                  book.id,
                  positions[book.id] ?? book.shortlist_position ?? idx + 1,
                ]),
              ),
            );

            function applyMoveToTopRank(book: ComparableBook) {
              const oldPos = positions[book.id] ?? 1;
              const next: Record<number, number> = { ...positions };
              for (const item of catalog) {
                const pos = next[item.id] ?? item.shortlist_position ?? 1;
                if (item.id === book.id) {
                  next[item.id] = 1;
                } else if (pos < oldPos) {
                  next[item.id] = pos + 1;
                }
              }
              positions = next;
              statusAnnouncement = \`Moved \${book.title} to position #1 of \${catalog.length}.\`;
              statusAnnouncementSeq += 1;
            }

            function openWithIds(ids: number[], el: Element | null) {
              actionError = "";
              actionErrorBookId = null;
              statusAnnouncement = "";
              comparedIds = ids;
              opener = el;
              open = true;
            }

            function handleClose() {
              open = false;
              actionError = "";
              actionErrorBookId = null;
              closeCount += 1;
            }

            function handleRemove(bookId: number) {
              if (actionErrorBookId === bookId) {
                actionError = "";
                actionErrorBookId = null;
              }
              removedCalls = [...removedCalls, bookId];
              const next = comparedIds.filter((id) => id !== bookId);
              if (next.length < MIN_COMPARE_BOOKS) {
                open = false;
                comparedIds = [];
                actionError = "";
                actionErrorBookId = null;
                void tick().then(() => {
                  fallbackBtnEl?.focus({ preventScroll: true });
                });
                return;
              }
              comparedIds = next;
            }

            async function handleMoveToTop(book: ComparableBook) {
              moveToTopCalls = [...moveToTopCalls, book.id];
              actionError = "";
              actionErrorBookId = null;
              if (moveMode === "immediate") {
                applyMoveToTopRank(book);
                return;
              }
              pendingPosition = true;
              await new Promise<void>((resolve) => {
                pendingMoveResolver = (outcome, errorMessage) => {
                  pendingMoveResolver = null;
                  if (outcome === "success") {
                    applyMoveToTopRank(book);
                  } else {
                    actionError =
                      errorMessage ?? "Shortlist position could not be saved.";
                    actionErrorBookId = book.id;
                  }
                  pendingPosition = false;
                  resolve();
                };
              });
            }

            const win = window as unknown as Record<string, unknown>;
            win.__getCompareHostState = () => ({
              open,
              comparedIds: [...comparedIds],
              pendingPosition,
              actionError,
              statusAnnouncement,
              positions: { ...positions },
              moveToTopCalls: [...moveToTopCalls],
              markReadCalls: [...markReadCalls],
              removedCalls: [...removedCalls],
              closeCount,
            });
            win.__setCompareHostOptions = (opts: {
              moveMode?: "immediate" | "deferred";
              showMarkRead?: boolean;
            }) => {
              if (opts.moveMode !== undefined) moveMode = opts.moveMode;
              if (opts.showMarkRead !== undefined) showMarkRead = opts.showMarkRead;
            };
            win.__resolvePendingMove = (
              outcome: "success" | "error",
              errorMessage?: string,
            ) => {
              pendingMoveResolver?.(outcome, errorMessage);
            };
            win.__resetCompareHostCalls = () => {
              pendingMoveResolver = null;
              pendingPosition = false;
              actionError = "";
              actionErrorBookId = null;
              statusAnnouncement = "";
              statusAnnouncementSeq = 0;
              showMarkRead = true;
              moveMode = "immediate";
              positions = { 101: 2, 102: 1, 103: 3, 104: 4 };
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
              {pendingPosition}
              {actionError}
              {statusAnnouncement}
              statusAnnouncementKey={\`shortlist-position-\${statusAnnouncementSeq}\`}
              {opener}
              fallback={() => fallbackBtnEl}
              onMoveToTop={handleMoveToTop}
              onMarkRead={showMarkRead
                ? (book) => {
                    markReadCalls = [...markReadCalls, book.id];
                    open = false;
                  }
                : undefined}
              onRemoveBook={handleRemove}
              onClose={handleClose}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_compare_modal_entry.ts": `
          import { mount } from "svelte";
          import "../../../routes/layout.css";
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

  it("retains focus while Move to #1 is pending, hands off focus on success, and announces status inside the dialog", async () => {
    const result = await session.evaluate<{
      pendingDisabled: boolean;
      pendingAriaDisabled: string | null;
      pendingAriaBusy: string | null;
      focusedAttrWhilePending: string | null;
      moveCallsAfterDuplicateClick: number[];
      afterSuccessDisabled: boolean;
      afterSuccessLabel: string;
      afterSuccessRank: string;
      focusedAttrAfterSuccess: string | null;
      statusTextInsideDialog: string;
      focusedCloseWhenNoMarkRead: boolean;
    }>(`
      (async () => {
        window.__resetCompareHostCalls();
        window.__setCompareHostOptions({ moveMode: 'deferred', showMarkRead: true });
        document.getElementById('open-compare-2').click();
        await new Promise((r) => setTimeout(r, 40));

        const moveBtn = document.querySelector('[data-compare-move-top="101"]');
        moveBtn.focus();
        moveBtn.click();
        await new Promise((r) => setTimeout(r, 25));

        const pendingDisabled = Boolean(moveBtn.disabled);
        const pendingAriaDisabled = moveBtn.getAttribute('aria-disabled');
        const pendingAriaBusy = moveBtn.getAttribute('aria-busy');
        const focusedAttrWhilePending =
          document.activeElement?.getAttribute('data-compare-move-top') ?? null;

        // Duplicate click while pending must be ignored.
        moveBtn.click();
        await new Promise((r) => setTimeout(r, 20));
        const moveCallsAfterDuplicateClick = window.__getCompareHostState().moveToTopCalls;

        window.__resolvePendingMove('success');
        await new Promise((r) => setTimeout(r, 40));

        const afterSuccessDisabled = Boolean(moveBtn.disabled);
        const afterSuccessLabel = moveBtn.textContent?.trim() ?? '';
        const afterSuccessRank =
          document.querySelector('[data-compare-rank="101"]')?.textContent?.trim() ?? '';
        const focusedAttrAfterSuccess =
          document.activeElement?.getAttribute('data-compare-mark-read') ?? null;
        const dialog = document.querySelector('dialog[open]');
        const statusTextInsideDialog =
          dialog?.querySelector('[role="status"]')?.textContent?.trim() ?? '';

        document.querySelector('[data-book-compare-close]')?.click();
        await new Promise((r) => setTimeout(r, 30));

        // Verify fallback to closeButton when onMarkRead is omitted.
        window.__resetCompareHostCalls();
        window.__setCompareHostOptions({ moveMode: 'deferred', showMarkRead: false });
        document.getElementById('open-compare-2').click();
        await new Promise((r) => setTimeout(r, 40));

        const moveBtnNoMarkRead = document.querySelector('[data-compare-move-top="101"]');
        moveBtnNoMarkRead.focus();
        moveBtnNoMarkRead.click();
        await new Promise((r) => setTimeout(r, 25));
        window.__resolvePendingMove('success');
        await new Promise((r) => setTimeout(r, 40));
        const focusedCloseWhenNoMarkRead =
          document.activeElement?.hasAttribute('data-book-compare-close') ?? false;

        document.querySelector('[data-book-compare-close]')?.click();
        await new Promise((r) => setTimeout(r, 30));

        return {
          pendingDisabled,
          pendingAriaDisabled,
          pendingAriaBusy,
          focusedAttrWhilePending,
          moveCallsAfterDuplicateClick,
          afterSuccessDisabled,
          afterSuccessLabel,
          afterSuccessRank,
          focusedAttrAfterSuccess,
          statusTextInsideDialog,
          focusedCloseWhenNoMarkRead,
        };
      })()
    `);

    expect(result.pendingDisabled).toBe(false);
    expect(result.pendingAriaDisabled).toBe("true");
    expect(result.pendingAriaBusy).toBe("true");
    expect(result.focusedAttrWhilePending).toBe("101");
    expect(result.moveCallsAfterDuplicateClick).toEqual([101]);
    expect(result.afterSuccessDisabled).toBe(true);
    expect(result.afterSuccessLabel).toBe("At #1");
    expect(result.afterSuccessRank).toBe("Shortlist #1");
    expect(result.focusedAttrAfterSuccess).toBe("101");
    expect(result.statusTextInsideDialog).toBe("Moved Piranesi to position #1 of 4.");
    expect(result.focusedCloseWhenNoMarkRead).toBe(true);
  });

  it("does not steal focus if the user moves focus to another control while Move to #1 is pending", async () => {
    const result = await session.evaluate<{
      focusedCloseBeforeResolve: boolean;
      focusedCloseAfterResolve: boolean;
    }>(`
      (async () => {
        window.__resetCompareHostCalls();
        window.__setCompareHostOptions({ moveMode: 'deferred', showMarkRead: true });
        document.getElementById('open-compare-2').click();
        await new Promise((r) => setTimeout(r, 40));

        const moveBtn = document.querySelector('[data-compare-move-top="101"]');
        const closeBtn = document.querySelector('[data-book-compare-close]');
        moveBtn.focus();
        moveBtn.click();
        await new Promise((r) => setTimeout(r, 25));

        closeBtn.focus();
        const focusedCloseBeforeResolve = document.activeElement === closeBtn;

        window.__resolvePendingMove('success');
        await new Promise((r) => setTimeout(r, 40));
        const focusedCloseAfterResolve = document.activeElement === closeBtn;

        closeBtn.click();
        await new Promise((r) => setTimeout(r, 30));

        return {
          focusedCloseBeforeResolve,
          focusedCloseAfterResolve,
        };
      })()
    `);

    expect(result.focusedCloseBeforeResolve).toBe(true);
    expect(result.focusedCloseAfterResolve).toBe(true);
  });

  it("shows a visible role=alert inside the dialog on Move to #1 failure and clears it on removal or retry", async () => {
    const result = await session.evaluate<{
      alertTextOnFailure: string;
      alertInsideDialog: boolean;
      focusedMoveBtnAfterFailure: string | null;
      moveBtnDisabledAfterFailure: boolean;
      alertPresentAfterRemovingFailingBook: boolean;
      alertTextOnSecondFailure: string;
      alertPresentWhileRetrying: boolean;
      focusedMarkReadAfterRetrySuccess: string | null;
      statusAfterRetrySuccess: string;
    }>(`
      (async () => {
        window.__resetCompareHostCalls();
        window.__setCompareHostOptions({ moveMode: 'deferred', showMarkRead: true });
        document.getElementById('open-compare-3').click();
        await new Promise((r) => setTimeout(r, 40));

        const dialog = document.querySelector('dialog[open]');
        const moveBtn101 = document.querySelector('[data-compare-move-top="101"]');
        moveBtn101.focus();
        moveBtn101.click();
        await new Promise((r) => setTimeout(r, 25));
        window.__resolvePendingMove('error', 'Server unavailable. Please try again.');
        await new Promise((r) => setTimeout(r, 40));

        const alertEl = dialog?.querySelector('[role="alert"]');
        const alertTextOnFailure = alertEl?.textContent?.trim() ?? '';
        const alertInsideDialog = Boolean(alertEl && dialog?.contains(alertEl));
        const focusedMoveBtnAfterFailure =
          document.activeElement?.getAttribute('data-compare-move-top') ?? null;
        const moveBtnDisabledAfterFailure = Boolean(moveBtn101.disabled);

        // Removing the failing book clears the inline alert.
        document.querySelector('[data-compare-remove="101"]').click();
        await new Promise((r) => setTimeout(r, 40));
        const alertPresentAfterRemovingFailingBook = Boolean(
          dialog?.querySelector('[role="alert"]'),
        );

        // Fail on 103, then retry and succeed.
        const moveBtn103 = document.querySelector('[data-compare-move-top="103"]');
        moveBtn103.focus();
        moveBtn103.click();
        await new Promise((r) => setTimeout(r, 25));
        window.__resolvePendingMove('error', 'Could not save shortlist rank.');
        await new Promise((r) => setTimeout(r, 40));
        const alertTextOnSecondFailure =
          dialog?.querySelector('[role="alert"]')?.textContent?.trim() ?? '';

        moveBtn103.click();
        await new Promise((r) => setTimeout(r, 25));
        const alertPresentWhileRetrying = Boolean(
          dialog?.querySelector('[role="alert"]'),
        );

        window.__resolvePendingMove('success');
        await new Promise((r) => setTimeout(r, 40));
        const focusedMarkReadAfterRetrySuccess =
          document.activeElement?.getAttribute('data-compare-mark-read') ?? null;
        const statusAfterRetrySuccess =
          dialog?.querySelector('[role="status"]')?.textContent?.trim() ?? '';

        document.querySelector('[data-book-compare-close]')?.click();
        await new Promise((r) => setTimeout(r, 30));

        return {
          alertTextOnFailure,
          alertInsideDialog,
          focusedMoveBtnAfterFailure,
          moveBtnDisabledAfterFailure,
          alertPresentAfterRemovingFailingBook,
          alertTextOnSecondFailure,
          alertPresentWhileRetrying,
          focusedMarkReadAfterRetrySuccess,
          statusAfterRetrySuccess,
        };
      })()
    `);

    expect(result.alertInsideDialog).toBe(true);
    expect(result.alertTextOnFailure).toBe("Server unavailable. Please try again.");
    expect(result.focusedMoveBtnAfterFailure).toBe("101");
    expect(result.moveBtnDisabledAfterFailure).toBe(false);
    expect(result.alertPresentAfterRemovingFailingBook).toBe(false);
    expect(result.alertTextOnSecondFailure).toBe("Could not save shortlist rank.");
    expect(result.alertPresentWhileRetrying).toBe(false);
    expect(result.focusedMarkReadAfterRetrySuccess).toBe("103");
    expect(result.statusAfterRetrySuccess).toBe(
      "Moved Alecto the Ninth to position #1 of 4.",
    );
  });

  it("keeps the move error in view when the dialog is scrolled down", async () => {
    await session.setViewport(800, 400);
    const result = await session.evaluate<{
      scrolled: number;
      alertVisible: boolean;
    }>(`
      (async () => {
        window.__resetCompareHostCalls();
        window.__setCompareHostOptions({ moveMode: 'deferred', showMarkRead: true });
        document.getElementById('open-compare-3').click();
        await new Promise((r) => setTimeout(r, 40));

        const dialog = document.querySelector('dialog[open]');
        document.querySelector('[data-compare-move-top="101"]').click();
        await new Promise((r) => setTimeout(r, 25));
        dialog.scrollTop = dialog.scrollHeight;
        window.__resolvePendingMove('error', 'Server unavailable. Please try again.');
        await new Promise((r) => setTimeout(r, 40));

        const alertEl = dialog.querySelector('[role="alert"]');
        const box = alertEl.getBoundingClientRect();
        const hit = document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2);
        const scrolled = dialog.scrollTop;
        const alertVisible = alertEl.contains(hit);

        document.querySelector('[data-book-compare-close]').click();
        await new Promise((r) => setTimeout(r, 30));
        return { scrolled, alertVisible };
      })()
    `);
    await session.setViewport(1280, 800);

    expect(result.scrolled).toBeGreaterThan(100);
    expect(result.alertVisible).toBe(true);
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

  it("updates estimated read and listen finish badges inline while keeping raw length visible", async () => {
    await session.setViewport(1280, 800);
    const result = await session.evaluate<{
      initialReadBadge: string;
      initialListenBadge: string;
      updatedReadBadge: string;
      updatedListenBadge: string;
      rawPageTextPresent: boolean;
      rawAudioTextPresent: boolean;
    }>(`
      (async () => {
        document.getElementById('open-compare-2').click();
        await new Promise((r) => setTimeout(r, 40));

        const initialReadBadge =
          document.querySelector('[data-compare-est-read="101"]')?.textContent?.trim() ?? '';
        const initialListenBadge =
          document.querySelector('[data-compare-est-listen="101"]')?.textContent?.trim() ?? '';

        const pagesInput = document.querySelector('[data-compare-pages-per-hour]');
        if (pagesInput instanceof HTMLInputElement) {
          pagesInput.value = '60';
          pagesInput.dispatchEvent(new Event('input', { bubbles: true }));
          pagesInput.dispatchEvent(new Event('change', { bubbles: true }));
        }
        const audioSelect = document.querySelector('[data-compare-audio-speed]');
        if (audioSelect instanceof HTMLSelectElement) {
          audioSelect.value = '1.5';
          audioSelect.dispatchEvent(new Event('change', { bubbles: true }));
        }
        await new Promise((r) => setTimeout(r, 40));

        const piranesiText =
          document.querySelector('[data-compare-book-column="101"]')?.textContent ?? '';
        const updatedReadBadge =
          document.querySelector('[data-compare-est-read="101"]')?.textContent?.trim() ?? '';
        const updatedListenBadge =
          document.querySelector('[data-compare-est-listen="101"]')?.textContent?.trim() ?? '';

        document.querySelector('[data-book-compare-close]')?.click();
        await new Promise((r) => setTimeout(r, 30));

        return {
          initialReadBadge,
          initialListenBadge,
          updatedReadBadge,
          updatedListenBadge,
          rawPageTextPresent: piranesiText.includes('272 pages'),
          rawAudioTextPresent: piranesiText.includes('6h 58m audio'),
        };
      })()
    `);

    expect(result.initialReadBadge).toBe("~6h 48m read");
    expect(result.initialListenBadge).toBe("~6h 58m at 1.0x");
    expect(result.updatedReadBadge).toBe("~4h 32m read");
    expect(result.updatedListenBadge).toBe("~4h 39m at 1.5x");
    expect(result.rawPageTextPresent).toBe(true);
    expect(result.rawAudioTextPresent).toBe(true);
  });
});
