import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("BookComponentsControl in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_book_components_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_BookComponentsHost.svelte": `
          <script lang="ts">
            import BookComponentsControl from "./BookComponentsControl.svelte";
            import type {
              BookComponent,
              BookComponentInput,
            } from "../../book-components.js";

            let nextId = 2;
            let components = $state<BookComponent[]>([
              {
                id: 1,
                candidate_id: 42,
                read_id: null,
                position: 1,
                title: "Tower of Babylon",
                component_type: "story",
                is_read: true,
                completed_at: "2026-01-10",
                rating: 4.5,
                note: "Inventive cosmology.",
              },
            ]);

            async function handleCreate(
              input: BookComponentInput,
            ): Promise<boolean> {
              const id = nextId++;
              components = [
                ...components,
                {
                  id,
                  candidate_id: 42,
                  read_id: null,
                  position: components.length + 1,
                  title: input.title,
                  component_type: input.component_type,
                  is_read: input.is_read,
                  completed_at: input.completed_at,
                  rating: input.rating,
                  note: input.note,
                },
              ];
              return true;
            }

            async function handleUpdate(
              componentId: number,
              input: BookComponentInput,
            ): Promise<boolean> {
              components = components.map((item) =>
                item.id === componentId
                  ? {
                      ...item,
                      title: input.title,
                      component_type: input.component_type,
                      is_read: input.is_read,
                      completed_at: input.completed_at,
                      rating: input.rating,
                      note: input.note,
                    }
                  : item,
              );
              return true;
            }

            async function handleReorder(orderedIds: number[]): Promise<boolean> {
              const byId = new Map(components.map((item) => [item.id, item]));
              components = orderedIds
                .map((id, idx) => {
                  const existing = byId.get(id);
                  return existing ? { ...existing, position: idx + 1 } : null;
                })
                .filter((item): item is BookComponent => item !== null);
              return true;
            }

            async function handleDelete(componentId: number): Promise<boolean> {
              components = components
                .filter((item) => item.id !== componentId)
                .map((item, idx) => ({ ...item, position: idx + 1 }));
              return true;
            }
          </script>

          <BookComponentsControl
            itemId={42}
            scope="shortlist"
            bookTitle="Stories of Your Life and Others"
            {components}
            onCreate={handleCreate}
            onUpdate={handleUpdate}
            onReorder={handleReorder}
            onDelete={handleDelete}
          />
        `,
        "src/lib/components/reader/__virtual_book_components_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_BookComponentsHost.svelte";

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

  it("adds, checks off, edits, reorders, and deletes pieces while updating the summary ratio", async () => {
    // Initial summary badge reflects 1 of 1 read
    expect(
      await session.evaluate(
        `document.querySelector('[data-book-components-summary="shortlist-42"]')?.textContent?.trim()`,
      ),
    ).toBe("1 of 1 read");

    // Open Contents panel
    await session.evaluate(
      `document.querySelector('[data-book-components-toggle="shortlist-42"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-components-panel="shortlist-42"]'))`,
        ),
      )
      .toBe(true);

    // Add a second unread piece with rating and note
    await session.evaluate(
      `document.querySelector('[data-book-components-add="shortlist-42"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-component-form="shortlist-42"]'))`,
        ),
      )
      .toBe(true);

    await session.evaluate(`
      (() => {
        const title = document.querySelector('[data-book-component-title-input="shortlist-42"]');
        title.value = "Story of Your Life";
        title.dispatchEvent(new Event("input", { bubbles: true }));
        const type = document.querySelector('[data-book-component-type-select="shortlist-42"]');
        type.value = "novella";
        type.dispatchEvent(new Event("change", { bubbles: true }));
        const rating = document.querySelector('[data-book-component-rating-select="shortlist-42"]');
        rating.value = "5";
        rating.dispatchEvent(new Event("change", { bubbles: true }));
        const note = document.querySelector('[data-book-component-note-input="shortlist-42"]');
        note.value = "Favorite piece in the collection.";
        note.dispatchEvent(new Event("input", { bubbles: true }));
        document.querySelector('[data-book-component-save="shortlist-42"]').click();
      })()
    `);

    // Summary ratio updates to 1 of 2 read and note/rating render
    await expect
      .poll(() =>
        session.evaluate(
          `document.querySelector('[data-book-components-summary="shortlist-42"]')?.textContent?.trim()`,
        ),
      )
      .toBe("1 of 2 read");
    expect(
      await session.evaluate(
        `document.querySelector('[data-book-component-rating="shortlist-42-2"]')?.textContent?.trim()`,
      ),
    ).toBe("5 ★");
    expect(
      await session.evaluate(
        `document.querySelector('[data-book-component-note="shortlist-42-2"]')?.textContent?.trim()`,
      ),
    ).toBe("Favorite piece in the collection.");

    // Toggle binary read checkoff on piece #2 -> 2 of 2 read
    await session.evaluate(
      `document.querySelector('[data-book-component-check="shortlist-42-2"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `document.querySelector('[data-book-components-summary="shortlist-42"]')?.textContent?.trim()`,
        ),
      )
      .toBe("2 of 2 read");

    // Reorder: move piece #2 up -> piece #2 is now first in the list
    await session.evaluate(
      `document.querySelector('[data-book-component-move-up="shortlist-42-2"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `[...document.querySelectorAll('[data-book-component-row]')].map((el) => el.getAttribute('data-book-component-row'))`,
        ),
      )
      .toEqual(["shortlist-42-2", "shortlist-42-1"]);

    // Delete piece #1 -> summary ratio returns to 1 of 1 read
    await session.evaluate(
      `document.querySelector('[data-book-component-delete="shortlist-42-1"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `document.querySelector('[data-book-components-summary="shortlist-42"]')?.textContent?.trim()`,
        ),
      )
      .toBe("1 of 1 read");
  });
});
