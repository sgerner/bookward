import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("CustomFieldsManager focus restoration and Escape dismissal in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile:
        "src/lib/components/reader/__virtual_custom_fields_focus_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_CustomFieldsFocusHost.svelte": `
          <script lang="ts">
            import CustomFieldsManager from "./CustomFieldsManager.svelte";

            let outerEscapeCount = $state(0);
            let mountKey = $state(0);

            (window as unknown as Record<string, unknown>).__testHost = {
              getOuterEscapeCount: () => outerEscapeCount,
              resetOuterEscapeCount: () => {
                outerEscapeCount = 0;
              },
              remount: () => {
                mountKey += 1;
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
            {#key mountKey}
              <CustomFieldsManager profileHeaders={{ "x-bookward-profile": "default" }} />
            {/key}
          </main>
        `,
        "src/lib/components/reader/__virtual_custom_fields_focus_entry.ts": `
          import { flushSync, mount } from "svelte";
          import Host from "./__virtual_CustomFieldsFocusHost.svelte";

          type MockDefinition = {
            id: number;
            slug: string;
            label: string;
            field_type: "text" | "select" | "number" | "boolean" | "date";
            options: string[];
            position: number;
          };

          let definitions: MockDefinition[] = [
            {
              id: 1,
              slug: "signed_copy",
              label: "Signed copy",
              field_type: "boolean",
              options: [],
              position: 0,
            },
            {
              id: 2,
              slug: "book_club",
              label: "Book club",
              field_type: "select",
              options: ["January", "February"],
              position: 1,
            },
            {
              id: 3,
              slug: "gift_giver",
              label: "Gift giver",
              field_type: "text",
              options: [],
              position: 2,
            },
          ];
          let maxDefinitions = 20;
          let holdPut = false;
          let putResolver: (() => void) | null = null;
          let holdDelete = false;
          let deleteResolver: (() => void) | null = null;

          (window as unknown as Record<string, unknown>).__cfApi = {
            reset: (nextDefs?: MockDefinition[], nextMax = 20) => {
              definitions = nextDefs
                ? nextDefs.map((d) => ({ ...d, options: [...d.options] }))
                : [
                    {
                      id: 1,
                      slug: "signed_copy",
                      label: "Signed copy",
                      field_type: "boolean",
                      options: [],
                      position: 0,
                    },
                    {
                      id: 2,
                      slug: "book_club",
                      label: "Book club",
                      field_type: "select",
                      options: ["January", "February"],
                      position: 1,
                    },
                    {
                      id: 3,
                      slug: "gift_giver",
                      label: "Gift giver",
                      field_type: "text",
                      options: [],
                      position: 2,
                    },
                  ];
              maxDefinitions = nextMax;
              holdPut = false;
              putResolver = null;
              holdDelete = false;
              deleteResolver = null;
            },
            setHoldPut: (val: boolean) => {
              holdPut = val;
            },
            resolvePut: () => {
              const fn = putResolver;
              putResolver = null;
              fn?.();
            },
            setHoldDelete: (val: boolean) => {
              holdDelete = val;
            },
            resolveDelete: () => {
              const fn = deleteResolver;
              deleteResolver = null;
              fn?.();
            },
          };

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input.toString();
            const method = (init?.method ?? "GET").toUpperCase();

            if (url === "/api/custom-fields" && method === "GET") {
              return new Response(
                JSON.stringify({
                  definitions,
                  max_definitions: maxDefinitions,
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }

            const idMatch = url.match(/^\\/api\\/custom-fields\\/(\\d+)$/);
            if (idMatch && method === "PUT") {
              if (holdPut) {
                await new Promise<void>((resolve) => {
                  putResolver = resolve;
                });
              }
              const id = Number(idMatch[1]);
              const body = JSON.parse(String(init?.body ?? "{}"));
              const existing = definitions.find((item) => item.id === id);
              if (!existing) {
                return new Response(JSON.stringify({ message: "Not found" }), {
                  status: 404,
                  headers: { "content-type": "application/json" },
                });
              }
              const updated: MockDefinition = {
                ...existing,
                label: body.label ?? existing.label,
                options: Array.isArray(body.options) ? body.options : existing.options,
              };
              definitions = definitions.map((item) =>
                item.id === id ? updated : item,
              );
              return new Response(JSON.stringify(updated), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            if (idMatch && method === "DELETE") {
              if (holdDelete) {
                await new Promise<void>((resolve) => {
                  deleteResolver = resolve;
                });
              }
              const id = Number(idMatch[1]);
              definitions = definitions.filter((item) => item.id !== id);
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

  it("moves focus to edit input with text selected, dismisses on Escape without bubbling, respects isComposing/pending, and restores focus on Cancel and Save", async () => {
    await waitForExpr(
      `document.querySelectorAll('[data-custom-field-item]').length === 3`,
    );

    // 1. Click Edit on field 1 -> focuses #edit-custom-field-label-1 and selects text
    await session.evaluate(`(() => {
      const editBtn = document.querySelector('[data-custom-field-edit="1"]');
      editBtn.focus();
      editBtn.click();
    })()`);

    await waitForExpr(
      `document.activeElement?.id === "edit-custom-field-label-1"`,
    );
    const editSelection = await session.evaluate<{
      value: string;
      selectionStart: number | null;
      selectionEnd: number | null;
    }>(`(() => {
      const input = document.getElementById("edit-custom-field-label-1");
      return {
        value: input.value,
        selectionStart: input.selectionStart,
        selectionEnd: input.selectionEnd,
      };
    })()`);
    expect(editSelection).toEqual({
      value: "Signed copy",
      selectionStart: 0,
      selectionEnd: "Signed copy".length,
    });

    // 2. Escape with isComposing=true is ignored
    await session.evaluate(`(() => {
      const input = document.getElementById("edit-custom-field-label-1");
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true, isComposing: true }));
    })()`);
    expect(
      await session.evaluate<boolean>(
        `document.getElementById("edit-custom-field-label-1") !== null`,
      ),
    ).toBe(true);

    // 3. Real Escape cancels edit, stops propagation, and restores focus to [data-custom-field-edit="1"]
    await session.evaluate(`window.__testHost.resetOuterEscapeCount()`);
    await session.pressKey("Escape");
    await waitForExpr(
      `document.getElementById("edit-custom-field-label-1") === null && document.activeElement?.getAttribute("data-custom-field-edit") === "1"`,
    );
    expect(
      await session.evaluate<number>(`window.__testHost.getOuterEscapeCount()`),
    ).toBe(0);

    // 4. Reopen edit, click Cancel button -> restores focus to [data-custom-field-edit="1"]
    await session.evaluate(`(() => {
      document.querySelector('[data-custom-field-edit="1"]').click();
    })()`);
    await waitForExpr(
      `document.activeElement?.id === "edit-custom-field-label-1"`,
    );
    await session.evaluate(`(() => {
      const cancelBtn = [...document.querySelectorAll('[data-custom-field-item="signed_copy"] button')].find(
        (b) => b.textContent?.trim() === "Cancel",
      );
      cancelBtn.focus();
      cancelBtn.click();
    })()`);
    await waitForExpr(
      `document.getElementById("edit-custom-field-label-1") === null && document.activeElement?.getAttribute("data-custom-field-edit") === "1"`,
    );

    // 5. Reopen edit, modify label, save while held pending -> Escape ignored while pending, then resolves & restores focus to [data-custom-field-edit="1"]
    await session.evaluate(`(() => {
      window.__cfApi.setHoldPut(true);
      document.querySelector('[data-custom-field-edit="1"]').click();
    })()`);
    await waitForExpr(
      `document.activeElement?.id === "edit-custom-field-label-1"`,
    );
    await session.evaluate(`(() => {
      const input = document.getElementById("edit-custom-field-label-1");
      input.value = "Autographed copy";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      window.__flush();
      const saveBtn = document.querySelector('[data-custom-field-save-edit="1"]');
      saveBtn.click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-custom-field-save-edit="1"]')?.disabled === true`,
    );

    // Escape while pending does not close editor
    await session.evaluate(`(() => {
      const input = document.getElementById("edit-custom-field-label-1");
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    })()`);
    expect(
      await session.evaluate<boolean>(
        `document.getElementById("edit-custom-field-label-1") !== null`,
      ),
    ).toBe(true);

    // Resolve PUT -> editor closes and focus returns to [data-custom-field-edit="1"]
    await session.evaluate(`(() => {
      window.__cfApi.setHoldPut(false);
      window.__cfApi.resolvePut();
    })()`);
    await waitForExpr(
      `document.getElementById("edit-custom-field-label-1") === null && document.activeElement?.getAttribute("data-custom-field-edit") === "1"`,
    );
  });

  it("focuses delete Cancel on open, dismisses on Escape and Cancel, and moves focus to adjacent row or create input on confirmDelete", async () => {
    await waitForExpr(
      `document.querySelectorAll('[data-custom-field-item]').length === 3`,
    );

    // 1. Click Delete on field 1 -> focuses delete Cancel button
    await session.evaluate(`(() => {
      const delBtn = document.querySelector('[data-custom-field-delete="1"]');
      delBtn.focus();
      delBtn.click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-custom-field-cancel-delete") === "1"`,
    );

    // 2. Press Escape -> dismisses delete confirm, stops propagation, restores focus to [data-custom-field-delete="1"]
    await session.evaluate(`window.__testHost.resetOuterEscapeCount()`);
    await session.pressKey("Escape");
    await waitForExpr(
      `document.querySelector('[data-custom-field-confirm-delete="1"]') === null && document.activeElement?.getAttribute("data-custom-field-delete") === "1"`,
    );
    expect(
      await session.evaluate<number>(`window.__testHost.getOuterEscapeCount()`),
    ).toBe(0);

    // 3. Reopen delete confirm, click Cancel -> restores focus to [data-custom-field-delete="1"]
    await session.evaluate(`(() => {
      document.querySelector('[data-custom-field-delete="1"]').click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-custom-field-cancel-delete") === "1"`,
    );
    await session.evaluate(`(() => {
      document.querySelector('[data-custom-field-cancel-delete="1"]').click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-custom-field-confirm-delete="1"]') === null && document.activeElement?.getAttribute("data-custom-field-delete") === "1"`,
    );

    // 4. Confirm delete on first row (id 1) while held pending -> Escape ignored while pending, then focuses adjacent row (id 2) delete button
    await session.evaluate(`(() => {
      window.__cfApi.setHoldDelete(true);
      document.querySelector('[data-custom-field-delete="1"]').click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-custom-field-cancel-delete") === "1"`,
    );
    await session.evaluate(`(() => {
      document.querySelector('[data-custom-field-confirm-delete="1"]').click();
    })()`);
    await waitForExpr(
      `document.querySelector('[data-custom-field-confirm-delete="1"]')?.disabled === true`,
    );

    await session.evaluate(`(() => {
      const btn = document.querySelector('[data-custom-field-cancel-delete="1"]');
      btn.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    })()`);
    expect(
      await session.evaluate<boolean>(
        `document.querySelector('[data-custom-field-confirm-delete="1"]') !== null`,
      ),
    ).toBe(true);

    await session.evaluate(`(() => {
      window.__cfApi.setHoldDelete(false);
      window.__cfApi.resolveDelete();
    })()`);
    await waitForExpr(
      `document.querySelectorAll('[data-custom-field-item]').length === 2 && document.activeElement?.getAttribute("data-custom-field-delete") === "2"`,
    );

    // 5. Delete last row (id 3 of [2, 3]) -> focuses previous row's delete button (id 2)
    await session.evaluate(`(() => {
      document.querySelector('[data-custom-field-delete="3"]').click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-custom-field-cancel-delete") === "3"`,
    );
    await session.evaluate(`(() => {
      document.querySelector('[data-custom-field-confirm-delete="3"]').click();
    })()`);
    await waitForExpr(
      `document.querySelectorAll('[data-custom-field-item]').length === 1 && document.activeElement?.getAttribute("data-custom-field-delete") === "2"`,
    );

    // 6. Delete final remaining row (id 2) -> focuses #new-custom-field-label
    await session.evaluate(`(() => {
      document.querySelector('[data-custom-field-delete="2"]').click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-custom-field-cancel-delete") === "2"`,
    );
    await session.evaluate(`(() => {
      document.querySelector('[data-custom-field-confirm-delete="2"]').click();
    })()`);
    await waitForExpr(
      `document.querySelectorAll('[data-custom-field-item]').length === 0 && document.activeElement?.id === "new-custom-field-label"`,
    );
  });

  it("falls back to #custom-fields-settings when #new-custom-field-label is disabled at limit", async () => {
    await session.evaluate(`(() => {
      window.__cfApi.reset(
        [
          {
            id: 10,
            slug: "edition",
            label: "Edition",
            field_type: "text",
            options: [],
            position: 0,
          },
        ],
        0,
      );
      window.__testHost.remount();
      window.__flush();
    })()`);

    await waitForExpr(
      `document.querySelector('[data-custom-field-delete="10"]') !== null && document.getElementById("new-custom-field-label")?.disabled === true`,
    );

    await session.evaluate(`(() => {
      document.querySelector('[data-custom-field-delete="10"]').click();
    })()`);
    await waitForExpr(
      `document.activeElement?.getAttribute("data-custom-field-cancel-delete") === "10"`,
    );
    await session.evaluate(`(() => {
      document.querySelector('[data-custom-field-confirm-delete="10"]').click();
    })()`);
    await waitForExpr(
      `document.querySelectorAll('[data-custom-field-item]').length === 0 && document.activeElement?.id === "custom-fields-settings"`,
    );
  });
});
