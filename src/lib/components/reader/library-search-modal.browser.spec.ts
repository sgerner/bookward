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
            import { onMount } from "svelte";
            import LibrarySearchModal from "./LibrarySearchModal.svelte";
            import {
              canOpenQuickJumpShortcut,
              type LibrarySearchItem,
            } from "#lib/library-search.js";

            let open = $state(false);
            let opener = $state.raw<Element | null>(null);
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
              open = false;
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
          </main>
        `,
        "src/lib/components/reader/__virtual_library_search_entry.ts": `
          import "../../../routes/layout.css";
          import { mount } from "svelte";
          import Host from "./__virtual_LibrarySearchHost.svelte";

          const fetchCalls: string[] = [];
          (window as unknown as Record<string, unknown>).__fetchCalls = fetchCalls;

          window.fetch = async (input: RequestInfo | URL) => {
            const url = typeof input === "string" ? input : input.toString();
            fetchCalls.push(url);
            if (url.startsWith("/api/library/search")) {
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
});
