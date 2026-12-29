import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("Unified library search quick-jump modal in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_library_search_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_LibrarySearchHost.svelte": `
          <script lang="ts">
            import { flushSync, onMount } from "svelte";
            import ModalDialog from "#lib/components/ModalDialog.svelte";
            import LibrarySearchModal from "./LibrarySearchModal.svelte";
            import {
              canOpenQuickJumpShortcut,
              type LibrarySearchItem,
            } from "#lib/library-search.js";

            let open = $state(false);
            let opener = $state.raw<Element | null>(null);
            let detailsOpen = $state(false);
            let detailsOpener = $state.raw<Element | null>(null);
            let openDetailsOnSelect = $state(false);
            let restoreFenced = $state(false);
            let otherDialogOpen = $state(false);
            let otherDialogEl = $state<HTMLDialogElement | null>(null);
            const selectedItems: LibrarySearchItem[] = [];

            function openSearch(trigger?: Element | null) {
              if (restoreFenced) return;
              opener = trigger ?? document.activeElement;
              open = true;
            }

            function handleSelect(item: LibrarySearchItem) {
              selectedItems.push(item);
              const savedOpener = opener;
              flushSync(() => {
                open = false;
              });
              if (openDetailsOnSelect && item.kind === "candidate") {
                detailsOpener = savedOpener ?? document.activeElement;
                detailsOpen = true;
              }
            }

            onMount(() => {
              const onKeydown = (event: KeyboardEvent) => {
                if (canOpenQuickJumpShortcut(event, { restoreFenced, isOpen: open })) {
                  event.preventDefault();
                  openSearch(document.activeElement);
                }
              };
              window.addEventListener("keydown", onKeydown);
              return () => window.removeEventListener("keydown", onKeydown);
            });

            (window as unknown as Record<string, unknown>).__searchHost = {
              setRestoreFenced: (value: boolean) => {
                restoreFenced = value;
              },
              openConflictingDialog: () => {
                otherDialogOpen = true;
                otherDialogEl?.showModal?.();
              },
              closeConflictingDialog: () => {
                otherDialogEl?.close?.();
                otherDialogOpen = false;
              },
              setOpenDetailsOnSelect: (value: boolean) => {
                openDetailsOnSelect = value;
              },
              isDetailsOpen: () => detailsOpen,
              getSelectedItems: () => [...selectedItems],
              isOpen: () => open,
            };
          </script>

          <main class="p-6">
            <button
              type="button"
              id="header-search-btn"
              onclick={(e) => openSearch(e.currentTarget)}
            >
              Search library
            </button>
            <dialog bind:this={otherDialogEl} aria-label="Conflicting dialog">
              {#if otherDialogOpen}
                <p>Other dialog</p>
              {/if}
            </dialog>
            <LibrarySearchModal
              {open}
              {opener}
              profileHeaders={{ "x-bookward-profile": "default" }}
              onClose={() => (open = false)}
              onSelect={handleSelect}
            />
            <ModalDialog
              open={detailsOpen}
              ariaLabel="Book details"
              opener={detailsOpener}
              onClose={() => (detailsOpen = false)}
            >
              <div data-followup-details-modal class="p-4">
                <h2>The Overstory</h2>
                <button
                  type="button"
                  id="close-details-btn"
                  onclick={() => (detailsOpen = false)}
                >
                  Close details
                </button>
              </div>
            </ModalDialog>
          </main>
        `,
        "src/lib/components/reader/__virtual_library_search_entry.ts": `
          import "../../../routes/layout.css";
          import { mount } from "svelte";
          import Host from "./__virtual_LibrarySearchHost.svelte";

          const fetchCalls: string[] = [];
          let failNextSearchMessage: string | null = null;
          (window as unknown as Record<string, unknown>).__fetchCalls = fetchCalls;
          (window as unknown as Record<string, unknown>).__searchControl = {
            failNextSearch: (message: string) => {
              failNextSearchMessage = message;
            },
            clearFetchCalls: () => {
              fetchCalls.length = 0;
            },
          };

          window.fetch = async (input: RequestInfo | URL) => {
            const url = typeof input === "string" ? input : input.toString();
            fetchCalls.push(url);
            if (url.startsWith("/api/library/search")) {
              if (failNextSearchMessage !== null) {
                const message = failNextSearchMessage;
                failNextSearchMessage = null;
                return new Response(JSON.stringify({ message }), {
                  status: 503,
                  headers: { "content-type": "application/json" },
                });
              }
              return new Response(
                JSON.stringify({
                  query: "solitude",
                  min_query_length: 2,
                  groups: {
                    books: {
                      items: [
                        {
                          kind: "read",
                          id: 11,
                          title: "Piranesi",
                          subtitle: "Susanna Clarke",
                          matched_field: "review",
                          snippet: "...captures quiet solitude inside the endless House...",
                          target: {
                            view: "decisions",
                            decision_filter: "read",
                            read_id: 11,
                            open_details: false,
                          },
                        },
                        {
                          kind: "candidate",
                          id: 22,
                          title: "The Overstory",
                          subtitle: "Richard Powers",
                          matched_field: "note",
                          snippet: "...recommended for meditative solitude...",
                          target: {
                            view: "saved",
                            candidate_id: 22,
                            open_details: true,
                          },
                        },
                      ],
                      total: 2,
                    },
                    quotes: {
                      items: [
                        {
                          kind: "quote",
                          id: 33,
                          title: '"The Beauty of the House is immeasurable..."',
                          subtitle: "Piranesi, p. 17",
                          matched_field: "quote_text",
                          snippet: "",
                          target: {
                            view: "decisions",
                            decision_filter: "read",
                            read_id: 11,
                            quote_id: 33,
                            open_details: false,
                          },
                        },
                      ],
                      total: 1,
                    },
                    notes: {
                      items: [
                        {
                          kind: "entity_note",
                          id: 44,
                          title: "Susanna Clarke",
                          subtitle: "Author note",
                          matched_field: "note",
                          snippet: "...writes atmospheric solitude and labyrinthine worlds...",
                          target: {
                            view: "decisions",
                            decision_filter: "read",
                            entity_type: "author",
                            entity_key: "susanna clarke",
                            entity_name: "Susanna Clarke",
                            open_details: false,
                          },
                        },
                      ],
                      total: 1,
                    },
                    lists: {
                      items: [
                        {
                          kind: "custom_list",
                          id: 55,
                          title: "Quiet Winter Reads",
                          subtitle: "Custom list",
                          matched_field: "description",
                          snippet: "...books about solitude and slow reflection...",
                          target: {
                            view: "saved",
                            list_id: 55,
                            open_details: false,
                          },
                        },
                      ],
                      total: 1,
                    },
                  },
                  total: 5,
                }),
                {
                  status: 200,
                  headers: { "content-type": "application/json" },
                },
              );
            }
            return new Response("Not found", { status: 404 });
          };

          const target = document.getElementById("app")!;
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

  async function waitForExpr(expr: string) {
    const ok = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 80; i++) {
        if (${expr}) return true;
        await new Promise((r) => setTimeout(r, 25));
      }
      return Boolean(${expr});
    })()`);
    expect(ok).toBe(true);
  }

  it("opens via trigger, fetches grouped results, supports ArrowDown/ArrowUp/Enter, and restores focus on Escape", async () => {
    // Open via trigger click
    await session.evaluate(`(() => {
      const btn = document.getElementById("header-search-btn");
      btn.focus();
      btn.click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("aria-label") === "Search library"`,
    );

    // Typing 1 char should not call fetch
    await session.evaluate(`(() => {
      const input = document.querySelector('dialog[open] input[aria-label="Search library"]');
      input.value = "s";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await new Promise((r) => setTimeout(r, 220));
    expect(
      await session.evaluate<number>(`window.__fetchCalls.length`),
    ).toBe(0);

    // Typing "solitude" fetches grouped results
    await session.evaluate(`(() => {
      const input = document.querySelector('dialog[open] input[aria-label="Search library"]');
      input.value = "solitude";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await waitForExpr(
      `document.querySelectorAll('dialog[open] [role="option"]').length === 5`,
    );

    // Verify all 4 group headings are rendered
    const groupLabels = await session.evaluate<string[]>(
      `Array.from(document.querySelectorAll('dialog[open] [role="group"]')).map((el) => el.getAttribute("aria-label"))`,
    );
    expect(groupLabels).toEqual([
      "Books (2)",
      "Quotes (1)",
      "Notes (1)",
      "Lists (1)",
    ]);

    // ArrowDown twice selects the 3rd option (quote), ArrowUp once selects the 2nd option (candidate)
    await session.evaluate(`(() => {
      const input = document.querySelector('dialog[open] input[aria-label="Search library"]');
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true, cancelable: true }));
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowUp", bubbles: true, cancelable: true }));
    })()`);
    const activeId = await session.evaluate<string>(
      `document.querySelector('dialog[open] [role="option"][aria-selected="true"]')?.id ?? ""`,
    );
    expect(activeId).toBe("library-search-opt-candidate-22");

    // Enter selects the active option and closes the modal
    await session.evaluate(`(() => {
      const input = document.querySelector('dialog[open] input[aria-label="Search library"]');
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    })()`);
    await waitForExpr(`!window.__searchHost.isOpen()`);
    const selected = await session.evaluate<Array<{ kind: string; id: number }>>(
      `window.__searchHost.getSelectedItems().map((item) => ({ kind: item.kind, id: item.id }))`,
    );
    expect(selected).toEqual([{ kind: "candidate", id: 22 }]);

    // Reopen via Ctrl+K and close via Escape -> focus returns to trigger
    await session.evaluate(`(() => {
      document.getElementById("header-search-btn").focus();
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "k", ctrlKey: true, bubbles: true, cancelable: true }));
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("aria-label") === "Search library"`,
    );
    await session.evaluate(`(() => {
      const dlg = document.querySelector("dialog[open]");
      dlg.dispatchEvent(new Event("cancel", { cancelable: true }));
    })()`);
    await waitForExpr(
      `!window.__searchHost.isOpen() && document.activeElement?.id === "header-search-btn"`,
    );

    // Guard: ignore Cmd+K when restoreFenced is active
    await session.evaluate(`(() => {
      window.__searchHost.setRestoreFenced(true);
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "k", metaKey: true, bubbles: true, cancelable: true }));
    })()`);
    expect(await session.evaluate<boolean>(`window.__searchHost.isOpen()`)).toBe(
      false,
    );

    // Guard: ignore Cmd+K when another native dialog is open
    await session.evaluate(`(() => {
      window.__searchHost.setRestoreFenced(false);
      window.__searchHost.openConflictingDialog();
      window.dispatchEvent(new KeyboardEvent("keydown", { key: "k", metaKey: true, bubbles: true, cancelable: true }));
    })()`);
    expect(await session.evaluate<boolean>(`window.__searchHost.isOpen()`)).toBe(
      false,
    );
    await session.evaluate(`window.__searchHost.closeConflictingDialog()`);
  });

  it("renders a Retry button on failed search, keeps focus inside the dialog on click or Enter retry, and loads results on recovery", async () => {
    // Trigger an error response on the next search
    await session.evaluate(`(() => {
      window.__searchControl.clearFetchCalls();
      window.__searchControl.failNextSearch("Search temporarily unavailable.");
      const btn = document.getElementById("header-search-btn");
      btn.focus();
      btn.click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("aria-label") === "Search library"`,
    );

    // Clear and re-type query so a fresh search fires
    await session.evaluate(`(() => {
      const input = document.querySelector('dialog[open] input[aria-label="Search library"]');
      input.value = "solitude";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await waitForExpr(
      `Boolean(document.querySelector('dialog[open] [role="alert"]')?.textContent?.includes("Search temporarily unavailable."))`,
    );

    // Verify Retry button is rendered and clicking it keeps focus inside the dialog on the search input
    const retryBtnText = await session.evaluate<string>(
      `Array.from(document.querySelectorAll('dialog[open] button')).find((b) => b.textContent?.trim() === "Retry")?.textContent?.trim() ?? ""`,
    );
    expect(retryBtnText).toBe("Retry");

    await session.evaluate(`(() => {
      const retryBtn = Array.from(document.querySelectorAll('dialog[open] button')).find(
        (b) => b.textContent?.trim() === "Retry",
      );
      retryBtn.focus();
      retryBtn.click();
    })()`);

    // Focus must move synchronously to the search input before the Retry button unmounts
    const activeAfterClick = await session.evaluate<string>(
      `document.activeElement?.getAttribute("aria-label") ?? ""`,
    );
    expect(activeAfterClick).toBe("Search library");

    // Results should load on recovery
    await waitForExpr(
      `document.querySelectorAll('dialog[open] [role="option"]').length === 5`,
    );
    expect(
      await session.evaluate<number>(`window.__fetchCalls.length`),
    ).toBe(2);

    // Now test Enter-to-retry: trigger another error with a new query
    await session.evaluate(`(() => {
      window.__searchControl.failNextSearch("Gateway timeout.");
      const input = document.querySelector('dialog[open] input[aria-label="Search library"]');
      input.value = "labyrinth";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await waitForExpr(
      `Boolean(document.querySelector('dialog[open] [role="alert"]')?.textContent?.includes("Gateway timeout."))`,
    );

    // Press Enter in the search input to retry
    await session.evaluate(`(() => {
      const input = document.querySelector('dialog[open] input[aria-label="Search library"]');
      input.focus();
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true, cancelable: true }));
    })()`);

    const activeAfterEnter = await session.evaluate<string>(
      `document.activeElement?.getAttribute("aria-label") ?? ""`,
    );
    expect(activeAfterEnter).toBe("Search library");

    await waitForExpr(
      `document.querySelectorAll('dialog[open] [role="option"]').length === 5`,
    );
    expect(
      await session.evaluate<number>(`window.__fetchCalls.length`),
    ).toBe(4);

    // Close modal via Escape to reset state
    await session.evaluate(`(() => {
      const dlg = document.querySelector("dialog[open]");
      dlg.dispatchEvent(new Event("cancel", { cancelable: true }));
    })()`);
    await waitForExpr(
      `!window.__searchHost.isOpen() && document.activeElement?.id === "header-search-btn"`,
    );
  });

  it("forwards the search opener to a follow-up book details dialog and restores focus to the trigger on close", async () => {
    await session.evaluate(`(() => {
      window.__searchHost.setOpenDetailsOnSelect(true);
      const btn = document.getElementById("header-search-btn");
      btn.focus();
      btn.click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("aria-label") === "Search library"`,
    );
    await waitForExpr(
      `document.querySelectorAll('dialog[open] [role="option"]').length === 5`,
    );

    // Select the candidate book result ("The Overstory", id 22)
    await session.evaluate(`(() => {
      const opt = document.getElementById("library-search-opt-candidate-22");
      opt.click();
    })()`);
    await waitForExpr(
      `!window.__searchHost.isOpen() && window.__searchHost.isDetailsOpen() && Boolean(document.querySelector('dialog[open] [data-followup-details-modal]'))`,
    );

    // Close the follow-up book details dialog -> focus must return to #header-search-btn
    await session.evaluate(`(() => {
      document.getElementById("close-details-btn").click();
    })()`);
    await waitForExpr(
      `!window.__searchHost.isDetailsOpen() && document.activeElement?.id === "header-search-btn"`,
    );

    await session.evaluate(`window.__searchHost.setOpenDetailsOnSelect(false)`);
  });

  it("scopes role=listbox and aria-controls to loaded results and keeps focus off document.body on non-modal selection", async () => {
    await session.evaluate(`(() => {
      window.__searchHost.setOpenDetailsOnSelect(false);
      window.__searchControl.clearFetchCalls();
      const btn = document.getElementById("header-search-btn");
      btn.focus();
      btn.click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("aria-label") === "Search library"`,
    );

    // Clear any prior query to inspect the empty state
    await session.evaluate(`(() => {
      const input = document.querySelector('dialog[open] input[aria-label="Search library"]');
      input.value = "";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await waitForExpr(
      `document.querySelectorAll('dialog[open] [role="option"]').length === 0`,
    );

    const emptyState = await session.evaluate<{
      hasListbox: boolean;
      ariaControls: string | null;
      ariaExpanded: string | null;
    }>(`(() => {
      const input = document.querySelector('dialog[open] input[aria-label="Search library"]');
      return {
        hasListbox: Boolean(document.querySelector('dialog[open] [role="listbox"]')),
        ariaControls: input?.getAttribute("aria-controls") ?? null,
        ariaExpanded: input?.getAttribute("aria-expanded") ?? null,
      };
    })()`);
    expect(emptyState).toEqual({
      hasListbox: false,
      ariaControls: null,
      ariaExpanded: "false",
    });

    // Error state: no listbox, no aria-controls, and Retry button is outside any listbox
    await session.evaluate(`(() => {
      window.__searchControl.failNextSearch("Search backend unavailable.");
      const input = document.querySelector('dialog[open] input[aria-label="Search library"]');
      input.value = "winter";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await waitForExpr(
      `Boolean(document.querySelector('dialog[open] [role="alert"]')?.textContent?.includes("Search backend unavailable."))`,
    );

    const errorState = await session.evaluate<{
      hasListbox: boolean;
      ariaControls: string | null;
      ariaExpanded: string | null;
      retryInsideListbox: boolean;
      hasRetryButton: boolean;
    }>(`(() => {
      const input = document.querySelector('dialog[open] input[aria-label="Search library"]');
      const retryBtn = Array.from(document.querySelectorAll('dialog[open] button')).find(
        (b) => b.textContent?.trim() === "Retry",
      );
      return {
        hasListbox: Boolean(document.querySelector('dialog[open] [role="listbox"]')),
        ariaControls: input?.getAttribute("aria-controls") ?? null,
        ariaExpanded: input?.getAttribute("aria-expanded") ?? null,
        retryInsideListbox: Boolean(retryBtn?.closest('[role="listbox"]')),
        hasRetryButton: Boolean(retryBtn),
      };
    })()`);
    expect(errorState).toEqual({
      hasListbox: false,
      ariaControls: null,
      ariaExpanded: "false",
      retryInsideListbox: false,
      hasRetryButton: true,
    });

    // Recover via Retry -> results render inside role="listbox" with matching aria-controls
    await session.evaluate(`(() => {
      const retryBtn = Array.from(document.querySelectorAll('dialog[open] button')).find(
        (b) => b.textContent?.trim() === "Retry",
      );
      retryBtn.click();
    })()`);
    await waitForExpr(
      `document.querySelectorAll('dialog[open] [role="option"]').length === 5`,
    );

    const resultsState = await session.evaluate<{
      listboxId: string | null;
      ariaControls: string | null;
      ariaExpanded: string | null;
      groupHeadingsHidden: boolean;
    }>(`(() => {
      const input = document.querySelector('dialog[open] input[aria-label="Search library"]');
      const listbox = document.querySelector('dialog[open] [role="listbox"]');
      const headings = Array.from(
        document.querySelectorAll('dialog[open] [role="listbox"] [role="group"] > div:first-child'),
      );
      return {
        listboxId: listbox?.id ?? null,
        ariaControls: input?.getAttribute("aria-controls") ?? null,
        ariaExpanded: input?.getAttribute("aria-expanded") ?? null,
        groupHeadingsHidden:
          headings.length === 4 &&
          headings.every((el) => el.getAttribute("aria-hidden") === "true"),
      };
    })()`);
    expect(resultsState).toEqual({
      listboxId: "library-search-results-listbox",
      ariaControls: "library-search-results-listbox",
      ariaExpanded: "true",
      groupHeadingsHidden: true,
    });

    // Non-modal selection (custom list) must keep focus off document.body and restore #header-search-btn
    await session.evaluate(`(() => {
      const listOpt = document.getElementById("library-search-opt-custom_list-55");
      listOpt.click();
    })()`);
    await waitForExpr(
      `!window.__searchHost.isOpen() && document.activeElement !== document.body && document.activeElement?.id === "header-search-btn"`,
    );
  });
});
