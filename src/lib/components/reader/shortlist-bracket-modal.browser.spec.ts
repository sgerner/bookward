import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ShortlistBracketModal in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_bracket_modal_entry.ts",
      includeTailwindAndLayoutCss: true,
      files: {
        "src/lib/components/reader/__virtual_BracketModalHost.svelte": `
          <script lang="ts">
            import ShortlistBracketModal from "./ShortlistBracketModal.svelte";
            import type { ComparableBook } from "#lib/book-compare.js";

            const catalog: ComparableBook[] = [
              {
                id: 201,
                title: "Piranesi",
                author: "Susanna Clarke",
                score: 94,
                explanation: ["Matches your 5-star fantasy reads"],
                page_count: 272,
                audio_minutes: 418,
                book_format: "print",
                genres: ["Fantasy", "Mystery"],
                moods: ["mysterious", "reflective"],
                pace: "medium",
                is_standalone: true,
                owned: true,
                shortlist_position: 2,
              },
              {
                id: 202,
                title: "The Left Hand of Darkness",
                author: "Ursula K. Le Guin",
                score: 91,
                explanation: ["Classic speculative fiction"],
                page_count: 304,
                book_format: "ebook",
                genres: ["Sci-Fi"],
                moods: ["reflective"],
                pace: "slow",
                series_label: "Hainish Cycle #4",
                owned: false,
                shortlist_position: 1,
              },
              {
                id: 203,
                title: "Alecto the Ninth",
                author: "Tamsyn Muir",
                score: 89,
                explanation: ["Next in a series you loved"],
                page_count: 512,
                book_format: "print",
                genres: ["Sci-Fi", "Fantasy"],
                moods: ["dark", "tense"],
                pace: "fast",
                series_label: "The Locked Tomb #4",
                series_continuation: true,
                content_warnings: "Violence",
                matched_content_warnings: ["Violence"],
                owned: true,
                shortlist_position: 3,
              },
              {
                id: 204,
                title: "The Goblin Emperor",
                author: "Katherine Addison",
                score: 87,
                explanation: ["Warm political fantasy"],
                page_count: 448,
                book_format: "audiobook",
                audio_minutes: 1020,
                genres: ["Fantasy"],
                moods: ["hopeful"],
                pace: "medium",
                is_standalone: true,
                owned: false,
                shortlist_position: 4,
              },
              {
                id: 205,
                title: "A Memory Called Empire",
                author: "Arkady Martine",
                score: 86,
                explanation: ["Strong worldbuilding"],
                page_count: 462,
                book_format: "ebook",
                genres: ["Sci-Fi"],
                moods: ["tense"],
                pace: "medium",
                series_label: "Teixcalaan #1",
                owned: true,
                shortlist_position: 5,
              },
              {
                id: 206,
                title: "The Dispossessed",
                author: "Ursula K. Le Guin",
                score: 85,
                explanation: ["Matches your political sci-fi reads"],
                page_count: 387,
                book_format: "print",
                genres: ["Sci-Fi"],
                moods: ["challenging"],
                pace: "slow",
                is_standalone: true,
                owned: false,
                shortlist_position: 6,
              },
              {
                id: 207,
                title: "The Spear Cuts Through Water",
                author: "Simon Jimenez",
                score: 84,
                explanation: ["Inventive narrative structure"],
                page_count: 512,
                book_format: "print",
                genres: ["Fantasy"],
                moods: ["emotional"],
                pace: "medium",
                is_standalone: true,
                owned: false,
                shortlist_position: 7,
              },
              {
                id: 208,
                title: "A Psalm for the Wild-Built",
                author: "Becky Chambers",
                score: 83,
                explanation: ["Short, cozy novella"],
                page_count: 160,
                book_format: "ebook",
                genres: ["Sci-Fi", "Cozy"],
                moods: ["hopeful", "lighthearted"],
                pace: "fast",
                series_label: "Monk & Robot #1",
                owned: true,
                shortlist_position: 8,
              },
            ];

            let open = $state(false);
            let launchMode = $state<"toolbar" | "selection">("toolbar");
            let selectedIds = $state<number[]>([]);
            let opener = $state<Element | null>(null);
            let fallbackBtnEl = $state<HTMLButtonElement | null>(null);
            let pendingPosition = $state(false);
            let actionError = $state("");
            let statusAnnouncement = $state("");
            let statusAnnouncementSeq = $state(0);
            let moveShouldFail = $state(false);
            let positions = $state<Record<number, number>>({
              201: 2,
              202: 1,
              203: 3,
              204: 4,
              205: 5,
              206: 6,
              207: 7,
              208: 8,
            });
            let moveToTopCalls = $state<number[]>([]);
            let markReadCalls = $state<number[]>([]);

            const shortlistBooks = $derived(
              catalog.map((book) => ({
                ...book,
                shortlist_position: positions[book.id] ?? book.shortlist_position,
              })),
            );
            const initialSelectedBooks = $derived(
              selectedIds
                .map((id) => shortlistBooks.find((b) => b.id === id))
                .filter((b): b is ComparableBook => Boolean(b)),
            );
            const positionsById = $derived(
              new Map<number, number>(
                Object.entries(positions).map(([id, pos]) => [Number(id), pos]),
              ),
            );

            async function handleMoveToTop(book: ComparableBook) {
              moveToTopCalls = [...moveToTopCalls, book.id];
              actionError = "";
              if (moveShouldFail) {
                actionError = "Shortlist position could not be saved.";
                return;
              }
              pendingPosition = true;
              await Promise.resolve();
              const next: Record<number, number> = { ...positions };
              const previousPos = next[book.id] ?? 1;
              for (const [idStr, pos] of Object.entries(next)) {
                const id = Number(idStr);
                if (id === book.id) {
                  next[id] = 1;
                } else if (pos < previousPos) {
                  next[id] = pos + 1;
                }
              }
              positions = next;
              statusAnnouncement = \`Moved \${book.title} to position #1 of \${catalog.length}.\`;
              statusAnnouncementSeq += 1;
              pendingPosition = false;
            }

            (window as unknown as Record<string, unknown>).__bracketHost = {
              setMoveShouldFail(fail: boolean) {
                moveShouldFail = fail;
              },
              getState() {
                return {
                  open,
                  moveToTopCalls: [...moveToTopCalls],
                  markReadCalls: [...markReadCalls],
                  positions: { ...positions },
                };
              },
              reset() {
                open = false;
                launchMode = "toolbar";
                selectedIds = [];
                opener = null;
                pendingPosition = false;
                actionError = "";
                statusAnnouncement = "";
                statusAnnouncementSeq = 0;
                moveShouldFail = false;
                positions = {
                  201: 2,
                  202: 1,
                  203: 3,
                  204: 4,
                  205: 5,
                  206: 6,
                  207: 7,
                  208: 8,
                };
                moveToTopCalls = [];
                markReadCalls = [];
              },
            };
          </script>

          <main class="p-6">
            <div class="flex gap-2">
              <button
                bind:this={fallbackBtnEl}
                type="button"
                id="open-toolbar-bracket"
                onclick={(e) => {
                  launchMode = "toolbar";
                  selectedIds = [];
                  opener = e.currentTarget;
                  open = true;
                }}
              >
                Bracket
              </button>
              <button
                type="button"
                id="open-selection-5-bracket"
                onclick={(e) => {
                  launchMode = "selection";
                  selectedIds = [201, 202, 203, 204, 205];
                  opener = e.currentTarget;
                  open = true;
                }}
              >
                Start bracket (5)
              </button>
            </div>

            <ShortlistBracketModal
              {open}
              {shortlistBooks}
              {initialSelectedBooks}
              {launchMode}
              shortlistPositionsById={positionsById}
              today="2026-12-21"
              {pendingPosition}
              {actionError}
              {statusAnnouncement}
              statusAnnouncementKey={\`shortlist-position-\${statusAnnouncementSeq}\`}
              {opener}
              fallback={() => fallbackBtnEl}
              onMoveToTop={handleMoveToTop}
              onMarkRead={(book) => {
                markReadCalls = [...markReadCalls, book.id];
                open = false;
              }}
              onClose={() => {
                open = false;
              }}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_bracket_modal_entry.ts": `
          import { mount } from "svelte";
          import "../../../routes/layout.css";
          import Host from "./__virtual_BracketModalHost.svelte";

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

  it("launches from toolbar setup, plays an 8-book bracket to champion, and promotes winner to #1", async () => {
    const result = await session.evaluate<{
      setupPhase: string | null;
      sizeOptions: string[];
      firstRoundLabel: string;
      secondRoundLabel: string;
      championId: string | null;
      championTitle: string;
      moveToTopCalls: number[];
      pinnedLabel: string;
      pinnedDisabled: boolean;
      announcements: string[];
    }>(`
      (async () => {
        const wait = () => new Promise((r) => setTimeout(r, 40));
        window.__bracketHost.reset();
        await wait();

        document.getElementById("open-toolbar-bracket").click();
        await wait();

        const modal = document.querySelector("[data-shortlist-bracket-modal]");
        const setupPhase = modal?.getAttribute("data-bracket-phase") ?? null;
        const sizeOptions = Array.from(
          document.querySelectorAll("[data-bracket-size-option]")
        ).map((el) => el.getAttribute("data-bracket-size-option"));

        document.querySelector("[data-bracket-start-btn]").click();
        await wait();

        const firstRoundLabel =
          document.querySelector("[data-bracket-round-badge]")?.textContent?.trim() ?? "";

        // Pick left book in Quarterfinal 1 (Piranesi beats Psalm)
        document.querySelector('[data-bracket-pick="left"]').click();
        await wait();
        const secondRoundLabel =
          document.querySelector("[data-bracket-round-badge]")?.textContent?.trim() ?? "";

        // Complete the remaining 6 picks always picking left so seed #1 (Piranesi, id 201) wins
        for (let i = 0; i < 6; i += 1) {
          document.querySelector('[data-bracket-pick="left"]').click();
          await wait();
        }

        const championEl = document.querySelector("[data-bracket-champion]");
        const championId = championEl?.getAttribute("data-bracket-champion") ?? null;
        const championTitle = championEl?.querySelector("h3")?.textContent?.trim() ?? "";

        // Click Move to #1
        const moveBtn = document.querySelector("[data-bracket-move-top]");
        moveBtn.click();
        await wait();

        const pinnedLabel = moveBtn.textContent?.trim() ?? "";
        const pinnedDisabled = moveBtn.disabled;
        const announcements = Array.from(
          document.querySelectorAll('[role="status"]')
        ).map((el) => el.textContent?.trim() ?? "").filter(Boolean);

        return {
          setupPhase,
          sizeOptions,
          firstRoundLabel,
          secondRoundLabel,
          championId,
          championTitle,
          moveToTopCalls: window.__bracketHost.getState().moveToTopCalls,
          pinnedLabel,
          pinnedDisabled,
          announcements,
        };
      })()
    `);

    expect(result.setupPhase).toBe("setup");
    expect(result.sizeOptions).toEqual(["4", "8"]);
    expect(result.firstRoundLabel).toBe("Quarterfinal 1 of 4");
    expect(result.secondRoundLabel).toBe("Quarterfinal 2 of 4");
    expect(result.championId).toBe("201");
    expect(result.championTitle).toBe("Piranesi");
    expect(result.moveToTopCalls).toEqual([201]);
    expect(result.pinnedLabel).toBe("At #1");
    expect(result.pinnedDisabled).toBe(true);
    expect(result.announcements.some((msg) => msg.includes("Moved Piranesi to position #1"))).toBe(true);
  });

  it("launches directly into matchup from 5-book selection with automatic byes, supports keyboard picks and undo", async () => {
    const result = await session.evaluate<{
      initialPhase: string | null;
      byeBadges: number;
      firstMatchId: string | null;
      afterLeftMatchId: string | null;
      afterUndoMatchId: string | null;
      championAfterUndoAndPick: string | null;
      statusAfterUndo: string[];
      closedOnEscape: boolean;
      restoredFocusId: string | null;
    }>(`
      (async () => {
        const wait = () => new Promise((r) => setTimeout(r, 40));
        window.__bracketHost.reset();
        await wait();

        const opener = document.getElementById("open-selection-5-bracket");
        opener.focus();
        opener.click();
        await wait();

        const modal = document.querySelector("[data-shortlist-bracket-modal]");
        const initialPhase = modal?.getAttribute("data-bracket-phase") ?? null;
        const byeBadges = Array.from(
          document.querySelectorAll("[data-bracket-summary] .badge")
        ).filter((el) => el.textContent?.trim() === "Bye").length;

        const firstMatchId =
          document.querySelector("[data-bracket-matchup]")?.getAttribute("data-bracket-matchup") ?? null;

        // Keyboard pick left with ArrowLeft
        window.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }));
        await wait();
        const afterLeftMatchId =
          document.querySelector("[data-bracket-matchup]")?.getAttribute("data-bracket-matchup") ?? null;

        // Undo via 'z' key
        window.dispatchEvent(new KeyboardEvent("keydown", { key: "z", bubbles: true }));
        await wait();
        const afterUndoMatchId =
          document.querySelector("[data-bracket-matchup]")?.getAttribute("data-bracket-matchup") ?? null;
        const statusAfterUndo = Array.from(
          document.querySelectorAll('[role="status"]')
        ).map((el) => el.textContent?.trim() ?? "").filter(Boolean);

        // Complete all 4 matchups using keyboard '2' (right)
        for (let i = 0; i < 4; i += 1) {
          window.dispatchEvent(new KeyboardEvent("keydown", { key: "2", bubbles: true }));
          await wait();
        }

        // Undo from champion screen and pick '1' (left) instead
        window.dispatchEvent(new KeyboardEvent("keydown", { key: "z", bubbles: true }));
        await wait();
        window.dispatchEvent(new KeyboardEvent("keydown", { key: "1", bubbles: true }));
        await wait();

        const championAfterUndoAndPick =
          document.querySelector("[data-bracket-champion]")?.getAttribute("data-bracket-champion") ?? null;

        // Close dialog via Escape / cancel event
        const dialog = document.querySelector("dialog");
        dialog.dispatchEvent(new Event("cancel", { cancelable: true }));
        await wait();

        return {
          initialPhase,
          byeBadges,
          firstMatchId,
          afterLeftMatchId,
          afterUndoMatchId,
          championAfterUndoAndPick,
          statusAfterUndo,
          closedOnEscape: !window.__bracketHost.getState().open,
          restoredFocusId: document.activeElement?.id ?? null,
        };
      })()
    `);

    expect(result.initialPhase).toBe("matchup");
    expect(result.byeBadges).toBe(3);
    expect(result.firstMatchId).toBe("r0-m1");
    expect(result.afterLeftMatchId).toBe("r1-m0");
    expect(result.afterUndoMatchId).toBe("r0-m1");
    expect(result.statusAfterUndo.some((msg) => msg.includes("Undid last pick"))).toBe(true);
    expect(result.championAfterUndoAndPick).toBe("205");
    expect(result.closedOnEscape).toBe(true);
    expect(result.restoredFocusId).toBe("open-selection-5-bracket");
  });

  it("shows an error alert on Move to #1 failure and supports Mark Read and Start new bracket", async () => {
    const result = await session.evaluate<{
      errorText: string;
      restartedPhase: string | null;
      markReadCalls: number[];
    }>(`
      (async () => {
        const wait = () => new Promise((r) => setTimeout(r, 40));
        window.__bracketHost.reset();
        window.__bracketHost.setMoveShouldFail(true);
        await wait();

        document.getElementById("open-toolbar-bracket").click();
        await wait();
        document.querySelector('[data-bracket-size-option="4"]').click();
        await wait();
        document.querySelector("[data-bracket-start-btn]").click();
        await wait();

        // Finish 4-book bracket (3 picks)
        for (let i = 0; i < 3; i += 1) {
          document.querySelector('[data-bracket-pick="left"]').click();
          await wait();
        }

        document.querySelector("[data-bracket-move-top]").click();
        await wait();
        const errorText =
          document.querySelector('[data-bracket-error] [role="alert"]')?.textContent?.trim() ?? "";

        // Start new bracket returns to setup
        document.querySelector("[data-bracket-restart-btn]").click();
        await wait();
        const restartedPhase =
          document.querySelector("[data-shortlist-bracket-modal]")?.getAttribute("data-bracket-phase") ?? null;

        // Start a fresh 4-book bracket and click Mark Read on champion
        document.querySelector('[data-bracket-size-option="4"]').click();
        await wait();
        document.querySelector("[data-bracket-start-btn]").click();
        await wait();
        for (let i = 0; i < 3; i += 1) {
          document.querySelector('[data-bracket-pick="left"]').click();
          await wait();
        }
        document.querySelector("[data-bracket-mark-read]").click();
        await wait();

        return {
          errorText,
          restartedPhase,
          markReadCalls: window.__bracketHost.getState().markReadCalls,
        };
      })()
    `);

    expect(result.errorText).toContain("Shortlist position could not be saved.");
    expect(result.restartedPhase).toBe("setup");
    expect(result.markReadCalls).toEqual([201]);
  });
});
