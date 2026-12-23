import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("Card editor focus restoration, Escape dismissal, and relationship retry in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile:
        "src/lib/components/reader/__virtual_editor_focus_escape_retry_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_EditorFocusEscapeRetryHost.svelte": `
          <script lang="ts">
            import BookLoanControls from "./BookLoanControls.svelte";
            import BookShelfAcquisitionControls from "./BookShelfAcquisitionControls.svelte";
            import BookRelationshipsControl from "./BookRelationshipsControl.svelte";
            import BookAwardControls from "./BookAwardControls.svelte";
            import type { BookLoan, BookLoanInput, BookHoldCheckoutInput } from "#lib/book-loans.js";
            import type { ShelfAcquisitionMetadata } from "#lib/shelf-acquisition.js";
            import type { BookRelationshipRecord } from "#lib/book-relationships.js";
            import type { BookAward, BookAwardInput } from "#lib/book-awards.js";

            let outerEscapeCount = $state(0);

            // --- Loan state ---
            let activeLoan = $state<BookLoan | null>(null);
            let loanPending = $state(false);
            let loanResolver: ((ok: boolean) => void) | null = null;

            async function handleLoanSave(input: BookLoanInput): Promise<boolean> {
              loanPending = true;
              const ok = await new Promise<boolean>((resolve) => {
                loanResolver = resolve;
              });
              loanPending = false;
              if (ok) {
                activeLoan = {
                  id: 1,
                  candidate_id: 1,
                  read_id: null,
                  direction: input.direction,
                  counterparty: input.counterparty,
                  loaned_at: input.loaned_at,
                  due_at: input.due_at ?? null,
                  returned_at: null,
                  note: input.note ?? "",
                  hold_status: input.hold_status ?? null,
                };
              }
              return ok;
            }

            async function handleLoanReturn(): Promise<boolean> {
              loanPending = true;
              const ok = await new Promise<boolean>((resolve) => {
                loanResolver = resolve;
              });
              loanPending = false;
              if (ok) {
                activeLoan = null;
              }
              return ok;
            }

            async function handleLoanCheckout(input?: BookHoldCheckoutInput): Promise<boolean> {
              loanPending = true;
              const ok = await new Promise<boolean>((resolve) => {
                loanResolver = resolve;
              });
              loanPending = false;
              if (ok && activeLoan) {
                activeLoan = {
                  ...activeLoan,
                  direction: "borrowed",
                  loaned_at: input?.loaned_at ?? activeLoan.loaned_at,
                  hold_status: null,
                };
              }
              return ok;
            }

            // --- Shelf state ---
            type ShelfCard = {
              id: number;
              title: string;
              shelfLocation: string | null;
              copyCondition: "new" | "like_new" | "good" | "fair" | "worn" | null;
            };
            let shelfCards = $state<ShelfCard[]>([
              { id: 10, title: "Piranesi", shelfLocation: "Shelf A", copyCondition: "good" },
              { id: 11, title: "Jonathan Strange", shelfLocation: null, copyCondition: null },
            ]);
            let shelfPending = $state(false);
            let shelfFilterDropsCard = $state(false);
            let shelfResolver: ((ok: boolean) => void) | null = null;

            async function handleShelfSave(cardId: number, input: ShelfAcquisitionMetadata): Promise<boolean> {
              shelfPending = true;
              const ok = await new Promise<boolean>((resolve) => {
                shelfResolver = resolve;
              });
              shelfPending = false;
              if (ok) {
                if (shelfFilterDropsCard) {
                  shelfCards = shelfCards.filter((card) => card.id !== cardId);
                } else {
                  shelfCards = shelfCards.map((card) =>
                    card.id === cardId
                      ? {
                          ...card,
                          shelfLocation: input.shelf_location ?? null,
                          copyCondition: input.copy_condition ?? null,
                        }
                      : card,
                  );
                }
              }
              return ok;
            }

            // --- Relationships state ---
            let relationships = $state<BookRelationshipRecord[]>([]);

            async function refreshRelationships() {
              const res = await fetch("/api/relationships");
              const data = await res.json();
              relationships = data.relationships ?? [];
            }

            // --- Awards state ---
            let awards = $state<BookAward[]>([
              {
                id: 10,
                candidate_id: 401,
                read_id: null,
                award_name: "Hugo Award",
                award_year: 2024,
                honor_level: "winner",
                category: "Best Novel",
              },
              {
                id: 11,
                candidate_id: 401,
                read_id: null,
                award_name: "Nebula Award",
                award_year: 2024,
                honor_level: "finalist",
                category: "Novel",
              },
            ]);
            let awardPending = $state(false);
            let nextAwardId = 12;

            async function handleAwardCreate(input: BookAwardInput): Promise<boolean> {
              awards = [
                ...awards,
                {
                  id: nextAwardId++,
                  candidate_id: 401,
                  read_id: null,
                  award_name: input.award_name,
                  award_year: input.award_year ?? null,
                  honor_level: input.honor_level,
                  category: input.category ?? "",
                },
              ];
              return true;
            }

            async function handleAwardUpdate(awardId: number, input: BookAwardInput): Promise<boolean> {
              awards = awards.map((a) =>
                a.id === awardId
                  ? {
                      ...a,
                      award_name: input.award_name,
                      award_year: input.award_year ?? null,
                      honor_level: input.honor_level,
                      category: input.category ?? "",
                    }
                  : a,
              );
              return true;
            }

            async function handleAwardDelete(awardId: number): Promise<boolean> {
              awards = awards.filter((a) => a.id !== awardId);
              return true;
            }

            (window as unknown as Record<string, unknown>).__testHost = {
              getOuterEscapeCount: () => outerEscapeCount,
              resetOuterEscapeCount: () => {
                outerEscapeCount = 0;
              },
              resolveLoan: (ok = true) => {
                const fn = loanResolver;
                loanResolver = null;
                fn?.(ok);
              },
              setLoanPending: (val: boolean) => {
                loanPending = val;
              },
              setActiveLoan: (loan: BookLoan | null) => {
                activeLoan = loan;
              },
              resolveShelf: (ok = true) => {
                const fn = shelfResolver;
                shelfResolver = null;
                fn?.(ok);
              },
              setShelfPending: (val: boolean) => {
                shelfPending = val;
              },
              setShelfFilterDropsCard: (val: boolean) => {
                shelfFilterDropsCard = val;
              },
              setAwardPending: (val: boolean) => {
                awardPending = val;
              },
              refreshRelationships,
            };
          </script>

          <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
          <main
            onkeydown={(event) => {
              if (event.key === "Escape") {
                outerEscapeCount += 1;
              }
            }}
          >
            <section data-test-section="loan">
              <BookLoanControls
                itemId={1}
                scope="shortlist"
                bookTitle="Piranesi"
                {activeLoan}
                pending={loanPending}
                onSave={handleLoanSave}
                onReturn={handleLoanReturn}
                onCheckoutHold={handleLoanCheckout}
              />
            </section>

            <section data-test-section="shelf">
              <select data-shortlist-inventory-filter aria-label="Inventory filter">
                <option value="all">All</option>
              </select>
              {#each shelfCards as card (card.id)}
                <BookShelfAcquisitionControls
                  itemId={card.id}
                  scope="shortlist"
                  bookTitle={card.title}
                  shelfLocation={card.shelfLocation}
                  copyCondition={card.copyCondition}
                  pending={shelfPending}
                  onSave={(input) => handleShelfSave(card.id, input)}
                />
              {/each}
            </section>

            <section data-test-section="relationships">
              <BookRelationshipsControl
                target={{ kind: "candidate", id: 301, title: "The Golden Compass", author: "Philip Pullman" }}
                {relationships}
                profileHeaders={{}}
                onRelationshipsChanged={refreshRelationships}
              />
            </section>

            <section data-test-section="awards">
              <BookAwardControls
                itemId={401}
                scope="shortlist"
                bookTitle="The Left Hand of Darkness"
                {awards}
                pending={awardPending}
                onCreate={handleAwardCreate}
                onUpdate={handleAwardUpdate}
                onDelete={handleAwardDelete}
              />
            </section>
          </main>
        `,
        "src/lib/components/reader/__virtual_editor_focus_escape_retry_entry.ts": `
          import { flushSync, mount } from "svelte";
          import Host from "./__virtual_EditorFocusEscapeRetryHost.svelte";

          let booksFetchAttempts = 0;
          let failBooksAttemptsRemaining = 2;
          let holdPostRelationship = false;
          let postRelationshipResolver: (() => void) | null = null;
          let nextRelId = 1;
          const relStore: Array<Record<string, unknown>> = [];

          const BOOKS = {
            "candidate:301": {
              book_type: "candidate",
              candidate_id: 301,
              read_id: null,
              title: "The Golden Compass",
              author: "Philip Pullman",
              status: "saved",
            },
            "candidate:302": {
              book_type: "candidate",
              candidate_id: 302,
              read_id: null,
              title: "The Subtle Knife",
              author: "Philip Pullman",
              status: "saved",
            },
            "candidate:303": {
              book_type: "candidate",
              candidate_id: 303,
              read_id: null,
              title: "The Amber Spyglass",
              author: "Philip Pullman",
              status: "saved",
            },
          };

          (window as unknown as Record<string, unknown>).__relApi = {
            getBooksFetchAttempts: () => booksFetchAttempts,
            setFailBooksAttemptsRemaining: (n: number) => {
              failBooksAttemptsRemaining = n;
            },
            setHoldPostRelationship: (val: boolean) => {
              holdPostRelationship = val;
            },
            resolvePostRelationship: () => {
              const fn = postRelationshipResolver;
              postRelationshipResolver = null;
              fn?.();
            },
            seedRelationships: () => {
              relStore.length = 0;
              relStore.push(
                {
                  id: 1,
                  relationship_type: "prequel",
                  inverse_type: "sequel_or_follows",
                  note: "",
                  created_at: "2026-04-01T00:00:00Z",
                  updated_at: "2026-04-01T00:00:00Z",
                  source: BOOKS["candidate:301"],
                  target: BOOKS["candidate:302"],
                },
                {
                  id: 2,
                  relationship_type: "companion",
                  inverse_type: "companion_to",
                  note: "",
                  created_at: "2026-04-01T00:00:00Z",
                  updated_at: "2026-04-01T00:00:00Z",
                  source: BOOKS["candidate:301"],
                  target: BOOKS["candidate:303"],
                },
              );
              nextRelId = 3;
            },
          };

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input.toString();
            const method = (init?.method ?? "GET").toUpperCase();

            if (url === "/api/relationships/books") {
              booksFetchAttempts += 1;
              if (failBooksAttemptsRemaining > 0) {
                failBooksAttemptsRemaining -= 1;
                return new Response(JSON.stringify({ message: "Temporary failure" }), {
                  status: 500,
                  headers: { "content-type": "application/json" },
                });
              }
              return new Response(
                JSON.stringify({
                  books: [
                    { kind: "candidate", id: 302, title: "The Subtle Knife", author: "Philip Pullman", status: "saved" },
                    { kind: "candidate", id: 303, title: "The Amber Spyglass", author: "Philip Pullman", status: "saved" },
                  ],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            if (url === "/api/relationships" && method === "GET") {
              return new Response(JSON.stringify({ relationships: [...relStore] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            if (url === "/api/relationships" && method === "POST") {
              if (holdPostRelationship) {
                await new Promise<void>((resolve) => {
                  postRelationshipResolver = resolve;
                });
              }
              const body = JSON.parse(String(init?.body ?? "{}"));
              const tgtKey = "candidate:" + body.target_candidate_id;
              const record = {
                id: nextRelId++,
                relationship_type: body.relationship_type,
                inverse_type: "companion_to",
                note: body.note ?? "",
                created_at: "2026-04-01T00:00:00Z",
                updated_at: "2026-04-01T00:00:00Z",
                source: BOOKS["candidate:301"],
                target: BOOKS[tgtKey as keyof typeof BOOKS] ?? BOOKS["candidate:302"],
              };
              relStore.push(record);
              return new Response(JSON.stringify(record), {
                status: 201,
                headers: { "content-type": "application/json" },
              });
            }

            const deleteMatch = url.match(/^\\/api\\/relationships\\/(\\d+)$/);
            if (deleteMatch && method === "DELETE") {
              const id = Number(deleteMatch[1]);
              const idx = relStore.findIndex((item) => item.id === id);
              if (idx >= 0) relStore.splice(idx, 1);
              return new Response(JSON.stringify({ deleted: true, id }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            return new Response("{}", { status: 404 });
          };

          mount(Host, { target: document.getElementById("app")! });
          (window as unknown as Record<string, unknown>).__flush = flushSync;
        `,
      },
    });

    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  async function waitForExpr(expr: string) {
    await expect
      .poll(() => session.evaluate<boolean>(`Boolean(${expr})`), {
        timeout: 5_000,
      })
      .toBe(true);
  }

  it("BookLoanControls keeps focus while pending, guards controls, handles Escape, and restores focus on Save, Cancel, Checkout Hold, and Return", async () => {
    // Open loan editor, fill counterparty, submit to enter pending state
    await session.evaluate(`(() => {
      const openBtn = document.querySelector('[data-book-loan-open="shortlist-1"]');
      openBtn.focus();
      openBtn.click();
      window.__flush();

      const counterparty = document.querySelector('[data-book-loan-counterparty="shortlist-1"]');
      counterparty.value = "Libby";
      counterparty.dispatchEvent(new Event("input", { bubbles: true }));

      const direction = document.querySelector('[data-book-loan-direction="shortlist-1"]');
      direction.value = "hold";
      direction.dispatchEvent(new Event("change", { bubbles: true }));
      window.__flush();

      const saveBtn = document.querySelector('[data-book-loan-save="shortlist-1"]');
      saveBtn.focus();
      saveBtn.click();
      window.__flush();
    })()`);

    // While pending: no native :disabled, focus stays on save button, select change and Escape are blocked
    const pendingState = await session.evaluate<{
      nativeDisabledCount: number;
      saveFocused: boolean;
      saveAriaDisabled: string | null;
      dirAriaDisabled: string | null;
      counterpartyReadOnly: boolean;
      directionAfterBlockedChange: string;
    }>(`(() => {
      const section = document.querySelector('[data-test-section="loan"]');
      const saveBtn = section.querySelector('[data-book-loan-save="shortlist-1"]');
      const dirSelect = section.querySelector('[data-book-loan-direction="shortlist-1"]');
      const counterparty = section.querySelector('[data-book-loan-counterparty="shortlist-1"]');

      dirSelect.value = "lent";
      dirSelect.dispatchEvent(new Event("change", { bubbles: true }));
      window.__flush();

      return {
        nativeDisabledCount: section.querySelectorAll(":disabled").length,
        saveFocused: document.activeElement === saveBtn,
        saveAriaDisabled: saveBtn.getAttribute("aria-disabled"),
        dirAriaDisabled: dirSelect.getAttribute("aria-disabled"),
        counterpartyReadOnly: counterparty.readOnly,
        directionAfterBlockedChange: dirSelect.value,
      };
    })()`);

    expect(pendingState).toEqual({
      nativeDisabledCount: 0,
      saveFocused: true,
      saveAriaDisabled: "true",
      dirAriaDisabled: "true",
      counterpartyReadOnly: true,
      directionAfterBlockedChange: "hold",
    });

    // Pressing Escape while pending must not close the form
    await session.pressKey("Escape");
    expect(
      await session.evaluate<boolean>(
        `document.querySelector('[data-book-loan-form="shortlist-1"]') !== null`,
      ),
    ).toBe(true);

    // Resolve save -> form closes and focus moves to data-book-loan-edit
    await session.evaluate(`window.__testHost.resolveLoan(true)`);
    await waitForExpr(
      `document.querySelector('[data-book-loan-form="shortlist-1"]') === null && document.activeElement?.getAttribute("data-book-loan-edit") === "shortlist-1"`,
    );

    // Reopen editor, press Escape inside an input -> closes form, restores focus to edit trigger, stops propagation
    await session.evaluate(`(() => {
      window.__testHost.resetOuterEscapeCount();
      document.querySelector('[data-book-loan-edit="shortlist-1"]').click();
      window.__flush();
      document.querySelector('[data-book-loan-counterparty="shortlist-1"]').focus();
    })()`);
    await session.pressKey("Escape");
    await waitForExpr(
      `document.querySelector('[data-book-loan-form="shortlist-1"]') === null && document.activeElement?.getAttribute("data-book-loan-edit") === "shortlist-1"`,
    );
    expect(
      await session.evaluate<number>(`window.__testHost.getOuterEscapeCount()`),
    ).toBe(0);

    // Reopen editor, click Cancel -> closes form and restores focus to edit trigger
    await session.evaluate(`(() => {
      document.querySelector('[data-book-loan-edit="shortlist-1"]').click();
      window.__flush();
      const cancelBtn = [...document.querySelectorAll('[data-book-loan-form="shortlist-1"] button')].find(
        (b) => b.textContent?.trim() === "Cancel",
      );
      cancelBtn.focus();
      cancelBtn.click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-book-loan-form="shortlist-1"]') === null && document.activeElement?.getAttribute("data-book-loan-edit") === "shortlist-1"`,
    );

    // Check out hold: stays focused while pending, then moves focus to data-book-loan-edit when checkout button unmounts
    await session.evaluate(`(() => {
      const checkoutBtn = document.querySelector('[data-book-loan-checkout="shortlist-1"]');
      checkoutBtn.focus();
      checkoutBtn.click();
      window.__flush();
    })()`);
    expect(
      await session.evaluate<boolean>(
        `document.activeElement?.getAttribute("data-book-loan-checkout") === "shortlist-1"`,
      ),
    ).toBe(true);

    await session.evaluate(`window.__testHost.resolveLoan(true)`);
    await waitForExpr(
      `document.querySelector('[data-book-loan-checkout="shortlist-1"]') === null && document.activeElement?.getAttribute("data-book-loan-edit") === "shortlist-1"`,
    );

    // Mark returned: stays focused while pending, then moves focus to data-book-loan-open when return button unmounts
    await session.evaluate(`(() => {
      const returnBtn = document.querySelector('[data-book-loan-return="shortlist-1"]');
      returnBtn.focus();
      returnBtn.click();
      window.__flush();
    })()`);
    expect(
      await session.evaluate<boolean>(
        `document.activeElement?.getAttribute("data-book-loan-return") === "shortlist-1"`,
      ),
    ).toBe(true);

    await session.evaluate(`window.__testHost.resolveLoan(true)`);
    await waitForExpr(
      `document.querySelector('[data-book-loan-return="shortlist-1"]') === null && document.activeElement?.getAttribute("data-book-loan-open") === "shortlist-1"`,
    );
  });

  it("BookShelfAcquisitionControls keeps focus on copy condition select while pending, handles Escape, and restores focus on Cancel, Save, Clear, and filtered card unmount", async () => {
    await session.evaluate(`(() => {
      const toggle = document.querySelector('[data-shelf-acquisition-toggle="shortlist-10"]');
      toggle.focus();
      toggle.click();
      window.__flush();

      const select = document.querySelector('[data-copy-condition-select="shortlist-10"]');
      select.focus();
      window.__testHost.setShelfPending(true);
      window.__flush();
    })()`);

    const pendingSelectState = await session.evaluate<{
      nativeDisabledCount: number;
      selectFocused: boolean;
      selectAriaDisabled: string | null;
      valueAfterBlockedChange: string;
    }>(`(() => {
      const section = document.querySelector('[data-test-section="shelf"]');
      const select = section.querySelector('[data-copy-condition-select="shortlist-10"]');
      select.value = "worn";
      select.dispatchEvent(new Event("change", { bubbles: true }));
      window.__flush();
      return {
        nativeDisabledCount: section.querySelectorAll(":disabled").length,
        selectFocused: document.activeElement === select,
        selectAriaDisabled: select.getAttribute("aria-disabled"),
        valueAfterBlockedChange: select.value,
      };
    })()`);

    expect(pendingSelectState).toEqual({
      nativeDisabledCount: 0,
      selectFocused: true,
      selectAriaDisabled: "true",
      valueAfterBlockedChange: "good",
    });

    // Escape ignored while pending
    await session.pressKey("Escape");
    expect(
      await session.evaluate<boolean>(
        `document.querySelector('[data-shelf-acquisition-form="shortlist-10"]') !== null`,
      ),
    ).toBe(true);

    // Clear pending, press Escape -> closes form, restores focus to toggle, stops propagation
    await session.evaluate(`(() => {
      window.__testHost.setShelfPending(false);
      window.__testHost.resetOuterEscapeCount();
      window.__flush();
      document.querySelector('[data-copy-condition-select="shortlist-10"]').focus();
    })()`);
    await session.pressKey("Escape");
    await waitForExpr(
      `document.querySelector('[data-shelf-acquisition-form="shortlist-10"]') === null && document.activeElement?.getAttribute("data-shelf-acquisition-toggle") === "shortlist-10"`,
    );
    expect(
      await session.evaluate<number>(`window.__testHost.getOuterEscapeCount()`),
    ).toBe(0);

    // Reopen and Save -> restores focus to toggle
    await session.evaluate(`(() => {
      document.querySelector('[data-shelf-acquisition-toggle="shortlist-10"]').click();
      window.__flush();
      const saveBtn = document.querySelector('[data-shelf-acquisition-save="shortlist-10"]');
      saveBtn.focus();
      saveBtn.click();
    })()`);
    await session.evaluate(`window.__testHost.resolveShelf(true)`);
    await waitForExpr(
      `document.querySelector('[data-shelf-acquisition-form="shortlist-10"]') === null && document.activeElement?.getAttribute("data-shelf-acquisition-toggle") === "shortlist-10"`,
    );

    // Reopen and Clear -> restores focus to toggle
    await session.evaluate(`(() => {
      document.querySelector('[data-shelf-acquisition-toggle="shortlist-10"]').click();
      window.__flush();
      const clearBtn = document.querySelector('[data-shelf-acquisition-clear="shortlist-10"]');
      clearBtn.focus();
      clearBtn.click();
    })()`);
    await session.evaluate(`window.__testHost.resolveShelf(true)`);
    await waitForExpr(
      `document.querySelector('[data-shelf-acquisition-form="shortlist-10"]') === null && document.activeElement?.getAttribute("data-shelf-acquisition-toggle") === "shortlist-10"`,
    );

    // When a save filters out card 10, focus moves to card 11's toggle, then to the inventory filter
    await session.evaluate(`(() => {
      window.__testHost.setShelfFilterDropsCard(true);
      document.querySelector('[data-shelf-acquisition-toggle="shortlist-10"]').click();
      window.__flush();
      const saveBtn = document.querySelector('[data-shelf-acquisition-save="shortlist-10"]');
      saveBtn.focus();
      saveBtn.click();
    })()`);
    await session.evaluate(`window.__testHost.resolveShelf(true)`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-shelf-acquisition-toggle") === "shortlist-11"`,
    );

    await session.evaluate(`(() => {
      document.querySelector('[data-shelf-acquisition-toggle="shortlist-11"]').click();
      window.__flush();
      const saveBtn = document.querySelector('[data-shelf-acquisition-save="shortlist-11"]');
      saveBtn.focus();
      saveBtn.click();
    })()`);
    await session.evaluate(`window.__testHost.resolveShelf(true)`);
    await waitForExpr(
      `document.activeElement?.hasAttribute("data-shortlist-inventory-filter")`,
    );
  });

  it("BookRelationshipsControl retries failed book loads inline keeping focus in panel, handles Escape, and restores focus on Add and Delete", async () => {
    // Open panel -> first /api/relationships/books fails -> inline Retry button renders
    await session.evaluate(`(() => {
      const toggle = document.querySelector('[data-book-relationships-toggle="candidate-301"]');
      toggle.focus();
      toggle.click();
    })()`);

    await waitForExpr(
      `document.querySelector('[data-book-relationships-retry="candidate-301"]') !== null`,
    );

    // Activate Retry when second attempt also fails -> panel stays open and focus returns to Retry button
    await session.evaluate(`(() => {
      const retry = document.querySelector('[data-book-relationships-retry="candidate-301"]');
      retry.focus();
      retry.click();
    })()`);
    await waitForExpr(
      `window.__relApi.getBooksFetchAttempts() === 2 && document.activeElement?.getAttribute("data-book-relationships-retry") === "candidate-301"`,
    );

    // Activate Retry when third attempt succeeds -> panel stays open, options load, focus moves inside panel
    await session.evaluate(`(() => {
      const retry = document.querySelector('[data-book-relationships-retry="candidate-301"]');
      retry.focus();
      retry.click();
    })()`);
    await waitForExpr(
      `window.__relApi.getBooksFetchAttempts() === 3 && document.querySelector('[data-book-relationship-option="candidate:302"]') !== null && document.querySelector('[data-book-relationships-panel="candidate-301"]').contains(document.activeElement)`,
    );

    // Escape closes panel, restores focus to toggle, and stops propagation
    await session.evaluate(`window.__testHost.resetOuterEscapeCount()`);
    await session.pressKey("Escape");
    await waitForExpr(
      `document.querySelector('[data-book-relationships-panel="candidate-301"]') === null && document.activeElement?.getAttribute("data-book-relationships-toggle") === "candidate-301"`,
    );
    expect(
      await session.evaluate<number>(`window.__testHost.getOuterEscapeCount()`),
    ).toBe(0);

    // Reopen, select a book, submit while holding POST -> Escape ignored while busy, then closes & restores focus to toggle
    await session.evaluate(`(() => {
      window.__relApi.setHoldPostRelationship(true);
      document.querySelector('[data-book-relationships-toggle="candidate-301"]').click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-book-relationship-option="candidate:302"]') !== null`,
    );
    await session.evaluate(`(() => {
      document.querySelector('[data-book-relationship-option="candidate:302"]').click();
      window.__flush();
      const submit = document.querySelector('[data-book-relationship-submit="candidate-301"]');
      submit.focus();
      submit.click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-book-relationship-submit="candidate-301"]')?.getAttribute("aria-busy") === "true"`,
    );

    await session.pressKey("Escape");
    expect(
      await session.evaluate<boolean>(
        `document.querySelector('[data-book-relationships-panel="candidate-301"]') !== null`,
      ),
    ).toBe(true);

    await session.evaluate(`(() => {
      window.__relApi.setHoldPostRelationship(false);
      window.__relApi.resolvePostRelationship();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-book-relationships-panel="candidate-301"]') === null && document.activeElement?.getAttribute("data-book-relationships-toggle") === "candidate-301"`,
    );

    // Seed two pills, delete first -> moves to second pill delete; delete second with panel closed -> moves to toggle
    await session.evaluate(`(async () => {
      window.__relApi.seedRelationships();
      await window.__testHost.refreshRelationships();
    })()`);
    await waitForExpr(
      `document.querySelectorAll('[data-book-relationships-control="candidate-301"] [data-book-relationship-delete]').length === 2`,
    );

    await session.evaluate(`(() => {
      const del1 = document.querySelector('[data-book-relationship-delete="1"]');
      del1.focus();
      del1.click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-book-relationship-delete") === "2"`,
    );

    await session.evaluate(`(() => {
      const del2 = document.querySelector('[data-book-relationship-delete="2"]');
      del2.focus();
      del2.click();
    })()`);
    await waitForExpr(
      `document.querySelectorAll('[data-book-relationships-control="candidate-301"] [data-book-relationship-delete]').length === 0 && document.activeElement?.getAttribute("data-book-relationships-toggle") === "candidate-301"`,
    );
  });

  it("BookAwardControls handles Escape and restores focus on Cancel, Save, and saved award deletion", async () => {
    await session.evaluate(`(() => {
      const toggle = document.querySelector('[data-book-award-toggle="shortlist-401"]');
      toggle.focus();
      toggle.click();
      window.__flush();
      document.querySelector('[data-book-award-name="shortlist-401"]').focus();
      window.__testHost.setAwardPending(true);
      window.__flush();
    })()`);

    // Escape ignored while pending
    await session.pressKey("Escape");
    expect(
      await session.evaluate<boolean>(
        `document.querySelector('[data-book-award-form="shortlist-401"]') !== null`,
      ),
    ).toBe(true);

    // Clear pending, press Escape -> closes form, restores focus to toggle, stops propagation
    await session.evaluate(`(() => {
      window.__testHost.setAwardPending(false);
      window.__testHost.resetOuterEscapeCount();
      window.__flush();
      document.querySelector('[data-book-award-name="shortlist-401"]').focus();
    })()`);
    await session.pressKey("Escape");
    await waitForExpr(
      `document.querySelector('[data-book-award-form="shortlist-401"]') === null && document.activeElement?.getAttribute("data-book-award-toggle") === "shortlist-401"`,
    );
    expect(
      await session.evaluate<number>(`window.__testHost.getOuterEscapeCount()`),
    ).toBe(0);

    // Reopen, click Cancel -> closes form and restores focus to toggle
    await session.evaluate(`(() => {
      document.querySelector('[data-book-award-toggle="shortlist-401"]').click();
      window.__flush();
      const cancel = document.querySelector('[data-book-award-cancel="shortlist-401"]');
      cancel.focus();
      cancel.click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-book-award-form="shortlist-401"]') === null && document.activeElement?.getAttribute("data-book-award-toggle") === "shortlist-401"`,
    );

    // Reopen, delete first award (10) -> focus moves to second award's delete button (11)
    await session.evaluate(`(() => {
      document.querySelector('[data-book-award-toggle="shortlist-401"]').click();
      window.__flush();
      const del10 = document.querySelector('[data-book-award-delete="shortlist-401-10"]');
      del10.focus();
      del10.click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-book-award-delete") === "shortlist-401-11"`,
    );

    // Delete last remaining award (11) -> focus moves to award name input
    await session.evaluate(`(() => {
      const del11 = document.querySelector('[data-book-award-delete="shortlist-401-11"]');
      del11.focus();
      del11.click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-book-award-name") === "shortlist-401"`,
    );

    // Submit a new award -> closes form and restores focus to toggle
    await session.evaluate(`(() => {
      const nameInput = document.querySelector('[data-book-award-name="shortlist-401"]');
      nameInput.value = "Locus Award";
      nameInput.dispatchEvent(new Event("input", { bubbles: true }));
      window.__flush();
      const saveBtn = document.querySelector('[data-book-award-save="shortlist-401"]');
      saveBtn.focus();
      saveBtn.click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-book-award-form="shortlist-401"]') === null && document.activeElement?.getAttribute("data-book-award-toggle") === "shortlist-401"`,
    );
  });
});
