import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ShelfPathBrowser focus restoration and Escape dismissal in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile:
        "src/lib/components/reader/__virtual_shelf_path_browser_focus_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_ShelfPathBrowserFocusHost.svelte": `
          <script lang="ts">
            import ShelfPathBrowser, {
              type ShelfRenameResult,
            } from "./ShelfPathBrowser.svelte";
            import { SHELF_FILTER_UNASSIGNED } from "#lib/shelf-acquisition.js";

            let shelfLocations = $state<Array<string | null>>([
              "Living Room > Bookcase A > Shelf 1",
              "Living Room > Bookcase A > Shelf 2",
              "Study > Wall Shelf",
              null,
            ]);
            let activePath = $state("Living Room");
            let activeMode = $state<"substring" | "branch">("branch");
            let outerEscapeCount = $state(0);
            let onRenamedBehavior = $state<
              "update" | "switch-unassigned" | "clear-all"
            >("update");

            function handleSelectPath(
              path: string,
              mode: "branch" | "substring",
            ) {
              activePath = path;
              activeMode = mode;
            }

            function handleRenamed(result: ShelfRenameResult) {
              if (onRenamedBehavior === "switch-unassigned") {
                activePath = SHELF_FILTER_UNASSIGNED;
                activeMode = "branch";
                return;
              }
              if (onRenamedBehavior === "clear-all") {
                activePath = "";
                activeMode = "substring";
                return;
              }
              const prefix = result.from_path;
              const replacement = result.to_path;
              shelfLocations = shelfLocations.map((loc) => {
                if (!loc) return loc;
                if (loc === prefix) return replacement;
                if (loc.startsWith(prefix + " > ")) {
                  return replacement + loc.slice(prefix.length);
                }
                return loc;
              });
              activePath = replacement;
              activeMode = "branch";
            }

            (window as unknown as Record<string, unknown>).__shelfBrowserHost = {
              getOuterEscapeCount: () => outerEscapeCount,
              resetOuterEscapeCount: () => {
                outerEscapeCount = 0;
              },
              getActivePath: () => activePath,
              setOnRenamedBehavior: (
                mode: "update" | "switch-unassigned" | "clear-all",
              ) => {
                onRenamedBehavior = mode;
              },
              setScenario: (scenario: "rooms" | "unassigned-only" | "empty") => {
                onRenamedBehavior = "update";
                if (scenario === "rooms") {
                  shelfLocations = [
                    "Living Room > Bookcase A > Shelf 1",
                    "Living Room > Bookcase A > Shelf 2",
                    "Study > Wall Shelf",
                    null,
                  ];
                  activePath = "Living Room";
                  activeMode = "branch";
                } else if (scenario === "unassigned-only") {
                  shelfLocations = [null, null];
                  activePath = SHELF_FILTER_UNASSIGNED;
                  activeMode = "branch";
                } else {
                  shelfLocations = [];
                  activePath = "Living Room";
                  activeMode = "branch";
                }
              },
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
            <button type="button" data-external-focus-target>
              External button
            </button>
            <ShelfPathBrowser
              scope="shortlist"
              {shelfLocations}
              {activePath}
              {activeMode}
              onSelectPath={handleSelectPath}
              onRenamed={handleRenamed}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_shelf_path_browser_focus_entry.ts": `
          import { flushSync, mount } from "svelte";
          import Host from "./__virtual_ShelfPathBrowserFocusHost.svelte";

          let holdRename = false;
          let renameResolver: ((ok: boolean) => void) | null = null;
          let lastRenameBody: Record<string, unknown> | null = null;

          (window as unknown as Record<string, unknown>).__flush = () => flushSync();
          (window as unknown as Record<string, unknown>).__renameApi = {
            setHoldRename: (hold: boolean) => {
              holdRename = hold;
            },
            resolveRename: (ok = true) => {
              const fn = renameResolver;
              renameResolver = null;
              fn?.(ok);
            },
            getLastRenameBody: () => lastRenameBody,
          };

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input.toString();
            if (url === "/api/shelf-locations/rename") {
              const body = JSON.parse(String(init?.body ?? "{}")) as {
                from_path?: string;
                to_path?: string;
                include_descendants?: boolean;
              };
              lastRenameBody = body;
              let ok = true;
              if (holdRename) {
                ok = await new Promise<boolean>((resolve) => {
                  renameResolver = resolve;
                });
              }
              if (!ok) {
                return new Response(
                  JSON.stringify({ message: "Rename failed" }),
                  {
                    status: 500,
                    headers: { "content-type": "application/json" },
                  },
                );
              }
              return new Response(
                JSON.stringify({
                  from_path: body.from_path ?? "",
                  to_path: body.to_path ?? "",
                  include_descendants: Boolean(body.include_descendants ?? true),
                  updated_copies: 2,
                  updated_reads: 0,
                  updated_candidates: 2,
                  total_updated: 2,
                }),
                {
                  status: 200,
                  headers: { "content-type": "application/json" },
                },
              );
            }
            return new Response(JSON.stringify({ message: "Not found" }), {
              status: 404,
              headers: { "content-type": "application/json" },
            });
          };

          const target = document.createElement("div");
          document.body.appendChild(target);
          mount(Host, { target });
        `,
      },
    });
    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  });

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

  it("transfers focus to the rename input on open, handles Escape with guards, and restores focus on Cancel", async () => {
    await session.evaluate(`(() => {
      window.__shelfBrowserHost.setScenario("rooms");
      window.__shelfBrowserHost.resetOuterEscapeCount();
      window.__flush();
      const trigger = document.querySelector('[data-shelf-browser-rename-trigger="shortlist"]');
      trigger.focus();
      trigger.click();
    })()`);

    await waitForExpr(
      `document.activeElement?.getAttribute("data-shelf-browser-rename-input") === "shortlist"`,
    );

    // Escape while IME composing must not close the rename form
    await session.evaluate(`(() => {
      const input = document.querySelector('[data-shelf-browser-rename-input="shortlist"]');
      input.dispatchEvent(new KeyboardEvent("keydown", {
        key: "Escape",
        bubbles: true,
        cancelable: true,
        isComposing: true,
      }));
    })()`);
    expect(
      await session.evaluate<boolean>(
        `document.querySelector('[data-shelf-browser-rename-form="shortlist"]') !== null`,
      ),
    ).toBe(true);

    // Escape when defaultPrevented is already true must not close the rename form
    await session.evaluate(`(() => {
      const input = document.querySelector('[data-shelf-browser-rename-input="shortlist"]');
      const listener = (e) => e.preventDefault();
      input.addEventListener("keydown", listener, { once: true });
      input.dispatchEvent(new KeyboardEvent("keydown", {
        key: "Escape",
        bubbles: true,
        cancelable: true,
      }));
    })()`);
    expect(
      await session.evaluate<boolean>(
        `document.querySelector('[data-shelf-browser-rename-form="shortlist"]') !== null`,
      ),
    ).toBe(true);

    // Normal Escape closes the form, stops propagation, and restores focus to the rename trigger
    await session.evaluate(`window.__shelfBrowserHost.resetOuterEscapeCount()`);
    await session.pressKey("Escape");
    await waitForExpr(
      `document.querySelector('[data-shelf-browser-rename-form="shortlist"]') === null && document.activeElement?.getAttribute("data-shelf-browser-rename-trigger") === "shortlist"`,
    );
    expect(
      await session.evaluate<number>(
        `window.__shelfBrowserHost.getOuterEscapeCount()`,
      ),
    ).toBe(0);

    // Reopen and click Cancel -> closes form and restores focus to the rename trigger
    await session.evaluate(`(() => {
      const trigger = document.querySelector('[data-shelf-browser-rename-trigger="shortlist"]');
      trigger.focus();
      trigger.click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-shelf-browser-rename-input") === "shortlist"`,
    );

    await session.evaluate(`(() => {
      const cancelBtn = document.querySelector('[data-shelf-browser-rename-cancel="shortlist"]');
      cancelBtn.focus();
      cancelBtn.click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-shelf-browser-rename-form="shortlist"]') === null && document.activeElement?.getAttribute("data-shelf-browser-rename-trigger") === "shortlist"`,
    );
  });

  it("restores focus on no-op and saved renames, respects pending Escape guard, does not steal external focus, and handles fallbacks", async () => {
    await session.evaluate(`(() => {
      window.__shelfBrowserHost.setScenario("rooms");
      window.__renameApi.setHoldRename(false);
      window.__flush();
      const trigger = document.querySelector('[data-shelf-browser-rename-trigger="shortlist"]');
      trigger.focus();
      trigger.click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-shelf-browser-rename-input") === "shortlist"`,
    );

    // No-op submit (unchanged path) closes form and restores focus to rename trigger
    await session.evaluate(`(() => {
      const saveBtn = document.querySelector('[data-shelf-browser-rename-save="shortlist"]');
      saveBtn.focus();
      saveBtn.click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-shelf-browser-rename-form="shortlist"]') === null && document.activeElement?.getAttribute("data-shelf-browser-rename-trigger") === "shortlist"`,
    );

    // Real rename with pending hold: Escape is ignored while pending, focus returns on resolve
    await session.evaluate(`(() => {
      window.__renameApi.setHoldRename(true);
      const trigger = document.querySelector('[data-shelf-browser-rename-trigger="shortlist"]');
      trigger.focus();
      trigger.click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-shelf-browser-rename-input") === "shortlist"`,
    );

    await session.evaluate(`(() => {
      const input = document.querySelector('[data-shelf-browser-rename-input="shortlist"]');
      input.value = "Den";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      window.__flush();
      const saveBtn = document.querySelector('[data-shelf-browser-rename-save="shortlist"]');
      saveBtn.focus();
      saveBtn.click();
      window.__flush();
    })()`);

    await waitForExpr(
      `document.querySelector('[data-shelf-browser-rename-save="shortlist"]')?.getAttribute("aria-busy") === "true"`,
    );

    // Escape while pending must not close the form
    await session.pressKey("Escape");
    expect(
      await session.evaluate<boolean>(
        `document.querySelector('[data-shelf-browser-rename-form="shortlist"]') !== null`,
      ),
    ).toBe(true);

    // Resolve rename -> form closes and focus returns to rename trigger
    await session.evaluate(`window.__renameApi.resolveRename(true)`);
    await waitForExpr(
      `document.querySelector('[data-shelf-browser-rename-form="shortlist"]') === null && document.activeElement?.getAttribute("data-shelf-browser-rename-trigger") === "shortlist"`,
    );
    expect(
      await session.evaluate<string>(
        `window.__shelfBrowserHost.getActivePath()`,
      ),
    ).toBe("Den");

    // Moving focus elsewhere while pending must not be stolen when rename resolves
    await session.evaluate(`(() => {
      window.__renameApi.setHoldRename(true);
      const trigger = document.querySelector('[data-shelf-browser-rename-trigger="shortlist"]');
      trigger.focus();
      trigger.click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-shelf-browser-rename-input") === "shortlist"`,
    );

    await session.evaluate(`(() => {
      const input = document.querySelector('[data-shelf-browser-rename-input="shortlist"]');
      input.value = "Parlor";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      window.__flush();
      const saveBtn = document.querySelector('[data-shelf-browser-rename-save="shortlist"]');
      saveBtn.focus();
      saveBtn.click();
      window.__flush();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-shelf-browser-rename-save="shortlist"]')?.getAttribute("aria-busy") === "true"`,
    );

    await session.evaluate(`(() => {
      document.querySelector('[data-external-focus-target]').focus();
      window.__renameApi.resolveRename(true);
    })()`);
    await waitForExpr(
      `document.querySelector('[data-shelf-browser-rename-form="shortlist"]') === null`,
    );
    expect(
      await session.evaluate<boolean>(
        `document.activeElement?.hasAttribute("data-external-focus-target")`,
      ),
    ).toBe(true);

    // Fallback to Clear button when rename trigger disappears (e.g., parent switches to Unassigned)
    await session.evaluate(`(() => {
      window.__renameApi.setHoldRename(false);
      window.__shelfBrowserHost.setOnRenamedBehavior("switch-unassigned");
      const trigger = document.querySelector('[data-shelf-browser-rename-trigger="shortlist"]');
      trigger.focus();
      trigger.click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-shelf-browser-rename-input") === "shortlist"`,
    );

    await session.evaluate(`(() => {
      const input = document.querySelector('[data-shelf-browser-rename-input="shortlist"]');
      input.value = "Lounge";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      window.__flush();
      const saveBtn = document.querySelector('[data-shelf-browser-rename-save="shortlist"]');
      saveBtn.focus();
      saveBtn.click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-shelf-browser-rename-form="shortlist"]') === null && document.activeElement?.getAttribute("data-shelf-browser-clear") === "shortlist"`,
    );

    // Fallback to first shelf tree button when both rename trigger and clear disappear
    await session.evaluate(`(() => {
      window.__shelfBrowserHost.setScenario("rooms");
      window.__shelfBrowserHost.setOnRenamedBehavior("clear-all");
      window.__flush();
      const trigger = document.querySelector('[data-shelf-browser-rename-trigger="shortlist"]');
      trigger.focus();
      trigger.click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-shelf-browser-rename-input") === "shortlist"`,
    );

    await session.evaluate(`(() => {
      const input = document.querySelector('[data-shelf-browser-rename-input="shortlist"]');
      input.value = "Gallery";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      window.__flush();
      const saveBtn = document.querySelector('[data-shelf-browser-rename-save="shortlist"]');
      saveBtn.focus();
      saveBtn.click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-shelf-browser-rename-form="shortlist"]') === null && document.activeElement?.getAttribute("data-shelf-browser-room") === "Living Room"`,
    );
  });

  it("hands focus to the first room or unassigned button on Clear and handles empty trees safely", async () => {
    // Rooms present -> Clear moves focus to first room button
    await session.evaluate(`(() => {
      window.__shelfBrowserHost.setScenario("rooms");
      window.__flush();
      const clearBtn = document.querySelector('[data-shelf-browser-clear="shortlist"]');
      clearBtn.focus();
      clearBtn.click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-shelf-browser-clear="shortlist"]') === null && document.activeElement?.getAttribute("data-shelf-browser-room") === "Living Room"`,
    );

    // Only unassigned books -> Clear moves focus to unassigned button
    await session.evaluate(`(() => {
      window.__shelfBrowserHost.setScenario("unassigned-only");
      window.__flush();
      const clearBtn = document.querySelector('[data-shelf-browser-clear="shortlist"]');
      clearBtn.focus();
      clearBtn.click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-shelf-browser-clear="shortlist"]') === null && document.activeElement?.getAttribute("data-shelf-browser-unassigned") === "shortlist"`,
    );

    // Empty tree -> Clear does not throw when no room or unassigned buttons exist
    await session.evaluate(`(() => {
      window.__shelfBrowserHost.setScenario("empty");
      window.__flush();
      const clearBtn = document.querySelector('[data-shelf-browser-clear="shortlist"]');
      clearBtn.focus();
      clearBtn.click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-shelf-browser-clear="shortlist"]') === null && window.__shelfBrowserHost.getActivePath() === ""`,
    );
  });
});
