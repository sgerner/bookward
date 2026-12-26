import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("BookShelfAcquisitionControls Copies and Editions in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_book_copies_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_BookCopiesHost.svelte": `
          <script lang="ts">
            import BookShelfAcquisitionControls from "./BookShelfAcquisitionControls.svelte";
            import type { BookCopy, BookCopyInput } from "../../book-copies.js";

            let nextId = 2;
            let copies = $state<BookCopy[]>([
              {
                id: 1,
                candidate_id: 42,
                read_id: null,
                is_primary: true,
                book_format: "print",
                isbn: "9780143127741",
                shelf_location: "Living Room",
                acquisition_source: "Indie Bookstore",
                acquired_at: "2024-01-15",
                purchase_price: "$24.00",
                copy_condition: "fine",
                inventory_status: "present",
                last_verified_at: "2025-01-01",
                note: "Signed hardcover",
                created_at: "2024-01-15T00:00:00Z",
                updated_at: "2024-01-15T00:00:00Z",
              },
            ]);
            let shelfLocation = $state<string | null>("Living Room");
            const recordedCreates: BookCopyInput[] = [];
            const recordedUpdates: Array<{ copyId: number; input: BookCopyInput }> = [];
            (window as unknown as Record<string, unknown>).__recordedCreates = recordedCreates;
            (window as unknown as Record<string, unknown>).__recordedUpdates = recordedUpdates;

            async function handleCreate(input: BookCopyInput): Promise<boolean> {
              recordedCreates.push({ ...input });
              const id = nextId++;
              const isPrimary = Boolean(input.is_primary);
              const next: BookCopy = {
                id,
                candidate_id: 42,
                read_id: null,
                is_primary: isPrimary,
                book_format: input.book_format ?? null,
                isbn: input.isbn ?? null,
                shelf_location: input.shelf_location ?? null,
                acquisition_source: input.acquisition_source ?? null,
                acquired_at: input.acquired_at ?? null,
                purchase_price: input.purchase_price ?? null,
                copy_condition: input.copy_condition ?? null,
                inventory_status: input.inventory_status ?? null,
                last_verified_at: input.last_verified_at ?? null,
                note: input.note ?? "",
                created_at: "2025-02-01T00:00:00Z",
                updated_at: "2025-02-01T00:00:00Z",
              };
              copies = isPrimary
                ? [next, ...copies.map((c) => ({ ...c, is_primary: false }))]
                : [...copies, next];
              if (isPrimary) shelfLocation = next.shelf_location;
              return true;
            }

            async function handleUpdate(copyId: number, input: BookCopyInput): Promise<boolean> {
              recordedUpdates.push({ copyId, input: { ...input } });
              copies = copies.map((c) =>
                c.id === copyId
                  ? {
                      ...c,
                      ...("book_format" in input ? { book_format: input.book_format ?? null } : {}),
                      ...("isbn" in input ? { isbn: input.isbn ?? null } : {}),
                      ...("shelf_location" in input ? { shelf_location: input.shelf_location ?? null } : {}),
                      ...("acquisition_source" in input ? { acquisition_source: input.acquisition_source ?? null } : {}),
                      ...("acquired_at" in input ? { acquired_at: input.acquired_at ?? null } : {}),
                      ...("purchase_price" in input ? { purchase_price: input.purchase_price ?? null } : {}),
                      ...("copy_condition" in input ? { copy_condition: input.copy_condition ?? null } : {}),
                      ...("note" in input ? { note: input.note ?? "" } : {}),
                    }
                  : c,
              );
              if (copies[0]?.id === copyId && "shelf_location" in input) {
                shelfLocation = input.shelf_location ?? null;
              }
              return true;
            }

            async function handlePromote(copyId: number): Promise<boolean> {
              copies = copies
                .map((c) => ({ ...c, is_primary: c.id === copyId }))
                .sort((a, b) => (a.is_primary === b.is_primary ? a.id - b.id : a.is_primary ? -1 : 1));
              shelfLocation = copies[0]?.shelf_location ?? null;
              return true;
            }

            async function handleDelete(copyId: number): Promise<boolean> {
              copies = copies.filter((c) => c.id !== copyId);
              if (copies.length > 0 && !copies.some((c) => c.is_primary)) {
                copies = copies.map((c, idx) => ({ ...c, is_primary: idx === 0 }));
              }
              shelfLocation = copies[0]?.shelf_location ?? null;
              return true;
            }
          </script>

          <BookShelfAcquisitionControls
            itemId={42}
            scope="shortlist"
            bookTitle="The Left Hand of Darkness"
            {shelfLocation}
            bookFormat={copies[0]?.book_format ?? "print"}
            {copies}
            copyCount={copies.length}
            onSave={async () => true}
            onCreateCopy={handleCreate}
            onUpdateCopy={handleUpdate}
            onPromoteCopy={handlePromote}
            onDeleteCopy={handleDelete}
          />
        `,
        "src/lib/components/reader/__virtual_book_copies_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_BookCopiesHost.svelte";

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

  it("adds, promotes, and deletes copies while updating copy count badge and primary shelf", async () => {
    // Initially 1 copy -> no multi-copy badge yet
    expect(
      await session.evaluate(
        `Boolean(document.querySelector('[data-book-copy-count-badge="shortlist-42"]'))`,
      ),
    ).toBe(false);

    // Open Copies & Editions panel
    await session.evaluate(
      `document.querySelector('[data-book-copies-toggle="shortlist-42"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-copies-panel="shortlist-42"]'))`,
        ),
      )
      .toBe(true);

    // Add a second copy (audiobook on Audio Library shelf)
    await session.evaluate(
      `document.querySelector('[data-book-copy-add="shortlist-42"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-copy-form="shortlist-42"]'))`,
        ),
      )
      .toBe(true);

    await session.evaluate(`
      (() => {
        const format = document.querySelector('[data-book-copy-format-select="shortlist-42"]');
        format.value = "audiobook";
        format.dispatchEvent(new Event("change", { bubbles: true }));
        const shelf = document.querySelector('[data-book-copy-shelf-input="shortlist-42"]');
        shelf.value = "Audio Library";
        shelf.dispatchEvent(new Event("input", { bubbles: true }));
        document.querySelector('[data-book-copy-save="shortlist-42"]').click();
      })()
    `);

    // Copy count badge now shows 2 copies
    await expect
      .poll(() =>
        session.evaluate(
          `document.querySelector('[data-book-copy-count-badge="shortlist-42"]')?.textContent?.trim()`,
        ),
      )
      .toBe("2 copies");

    // Creating a new copy sends the full payload including is_primary.
    const creates = await session.evaluate(`window.__recordedCreates`);
    expect(creates).toEqual([
      {
        book_format: "audiobook",
        isbn: null,
        shelf_location: "Audio Library",
        ddc: null,
        lcc: null,
        call_number: null,
        acquisition_source: null,
        acquired_at: null,
        purchase_price: null,
        copy_condition: null,
        note: "",
        is_primary: false,
      },
    ]);

    // Promote copy 2 to primary -> shelf location badge updates to Audio Library
    await session.evaluate(
      `document.querySelector('[data-book-copy-promote="shortlist-42-2"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `document.querySelector('[data-shelf-location-badge="shortlist-42"]')?.textContent?.trim()`,
        ),
      )
      .toContain("Audio Library");

    // Delete copy 2 -> count drops back to 1 and badge hides
    await session.evaluate(
      `document.querySelector('[data-book-copy-delete="shortlist-42-2"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-copy-count-badge="shortlist-42"]'))`,
        ),
      )
      .toBe(false);
  });

  it("submits only changed fields on copy edit, supports clearing fields, and closes without request on no-op", async () => {
    // Open edit form for copy 1
    await session.evaluate(
      `document.querySelector('[data-book-copy-edit="shortlist-42-1"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-copy-form="shortlist-42"]'))`,
        ),
      )
      .toBe(true);

    // Submit with no changes -> closes form without calling onUpdateCopy
    await session.evaluate(
      `document.querySelector('[data-book-copy-save="shortlist-42"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-copy-form="shortlist-42"]'))`,
        ),
      )
      .toBe(false);
    expect(await session.evaluate(`window.__recordedUpdates`)).toEqual([]);

    // Edit only note -> sends only { note } and omits unchanged shelf/format/condition/source
    await session.evaluate(
      `document.querySelector('[data-book-copy-edit="shortlist-42-1"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-copy-form="shortlist-42"]'))`,
        ),
      )
      .toBe(true);

    await session.evaluate(`
      (() => {
        const note = document.querySelector('[data-book-copy-note-input="shortlist-42"]');
        note.value = "Updated note only";
        note.dispatchEvent(new Event("input", { bubbles: true }));
        document.querySelector('[data-book-copy-save="shortlist-42"]').click();
      })()
    `);
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-copy-form="shortlist-42"]'))`,
        ),
      )
      .toBe(false);
    expect(await session.evaluate(`window.__recordedUpdates`)).toEqual([
      {
        copyId: 1,
        input: { note: "Updated note only" },
      },
    ]);

    // Clear shelf_location -> sends { shelf_location: null } only
    await session.evaluate(
      `document.querySelector('[data-book-copy-edit="shortlist-42-1"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-copy-form="shortlist-42"]'))`,
        ),
      )
      .toBe(true);

    await session.evaluate(`
      (() => {
        const shelf = document.querySelector('[data-book-copy-shelf-input="shortlist-42"]');
        shelf.value = "";
        shelf.dispatchEvent(new Event("input", { bubbles: true }));
        document.querySelector('[data-book-copy-save="shortlist-42"]').click();
      })()
    `);
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-copy-form="shortlist-42"]'))`,
        ),
      )
      .toBe(false);
    expect(await session.evaluate(`window.__recordedUpdates`)).toEqual([
      {
        copyId: 1,
        input: { note: "Updated note only" },
      },
      {
        copyId: 1,
        input: { shelf_location: null },
      },
    ]);
  });

  it("supports recording an unhaul, setting replacement value, and retains Delete permanently", async () => {
    await session.evaluate(`
      (() => {
        window.__recordedUpdates.length = 0;
        if (!document.querySelector('[data-book-copies-panel="shortlist-42"]')) {
          document.querySelector('[data-book-copies-toggle="shortlist-42"]').click();
        }
      })()
    `);
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-copies-panel="shortlist-42"]'))`,
        ),
      )
      .toBe(true);

    // Delete button is explicitly labeled "Delete permanently"
    const deleteLabel = await session.evaluate<string>(
      `document.querySelector('[data-book-copy-delete="shortlist-42-1"]')?.textContent?.trim() ?? ''`,
    );
    expect(deleteLabel).toBe("Delete permanently");

    // Edit copy 1 to set replacement_value
    await session.evaluate(
      `document.querySelector('[data-book-copy-edit="shortlist-42-1"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-copy-replacement-input="shortlist-42"]'))`,
        ),
      )
      .toBe(true);

    await session.evaluate(`
      (() => {
        const rep = document.querySelector('[data-book-copy-replacement-input="shortlist-42"]');
        rep.value = "$65.00";
        rep.dispatchEvent(new Event("input", { bubbles: true }));
        document.querySelector('[data-book-copy-save="shortlist-42"]').click();
      })()
    `);
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-copy-form="shortlist-42"]'))`,
        ),
      )
      .toBe(false);

    // Record unhaul on copy 1 -> sends disposition_status, deaccessioned_at, disposal_proceeds, note via onUpdateCopy
    await session.evaluate(
      `document.querySelector('[data-book-copy-unhaul="shortlist-42-1"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-copy-unhaul-form="shortlist-42"]'))`,
        ),
      )
      .toBe(true);

    await session.evaluate(`
      (() => {
        const status = document.querySelector('[data-book-copy-unhaul-status="shortlist-42"]');
        status.value = "sold";
        status.dispatchEvent(new Event("change", { bubbles: true }));
        const date = document.querySelector('[data-book-copy-unhaul-date="shortlist-42"]');
        date.value = "2026-05-10";
        date.dispatchEvent(new Event("input", { bubbles: true }));
        const proceeds = document.querySelector('[data-book-copy-unhaul-proceeds="shortlist-42"]');
        proceeds.value = "$14.00";
        proceeds.dispatchEvent(new Event("input", { bubbles: true }));
        const note = document.querySelector('[data-book-copy-unhaul-note="shortlist-42"]');
        note.value = "Sold at used shop";
        note.dispatchEvent(new Event("input", { bubbles: true }));
        document.querySelector('[data-book-copy-unhaul-save="shortlist-42"]').click();
      })()
    `);

    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-copy-unhaul-form="shortlist-42"]'))`,
        ),
      )
      .toBe(false);

    expect(await session.evaluate(`window.__recordedUpdates`)).toEqual([
      {
        copyId: 1,
        input: { replacement_value: "$65.00" },
      },
      {
        copyId: 1,
        input: {
          disposition_status: "sold",
          deaccessioned_at: "2026-05-10",
          disposal_proceeds: "$14.00",
          note: "Sold at used shop",
        },
      },
    ]);
  });
});
