import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("BookCompanionLinksControl in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile:
        "src/lib/components/reader/__virtual_book_companion_links_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_BookCompanionLinksHost.svelte": `
          <script lang="ts">
            import BookCompanionLinksControl from "./BookCompanionLinksControl.svelte";
            import type {
              BookCompanionLink,
              BookCompanionLinkInput,
            } from "../../book-companion-links.js";

            let nextId = 2;
            let links = $state<BookCompanionLink[]>([
              {
                id: 1,
                candidate_id: 77,
                read_id: null,
                title: "Author Interview",
                url: "https://example.com/piranesi-interview",
                note: "Discusses the labyrinth.",
              },
            ]);

            async function handleCreate(
              input: BookCompanionLinkInput,
            ): Promise<boolean> {
              const id = nextId++;
              links = [
                ...links,
                {
                  id,
                  candidate_id: 77,
                  read_id: null,
                  title: input.title,
                  url: input.url,
                  note: input.note,
                },
              ];
              return true;
            }

            async function handleUpdate(
              linkId: number,
              input: BookCompanionLinkInput,
            ): Promise<boolean> {
              links = links.map((item) =>
                item.id === linkId
                  ? {
                      ...item,
                      title: input.title,
                      url: input.url,
                      note: input.note,
                    }
                  : item,
              );
              return true;
            }

            async function handleDelete(linkId: number): Promise<boolean> {
              links = links.filter((item) => item.id !== linkId);
              return true;
            }
          </script>

          <BookCompanionLinksControl
            itemId={77}
            scope="shortlist"
            bookTitle="Piranesi"
            {links}
            onCreate={handleCreate}
            onUpdate={handleUpdate}
            onDelete={handleDelete}
          />
        `,
        "src/lib/components/reader/__virtual_book_companion_links_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_BookCompanionLinksHost.svelte";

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

  it("renders saved links with target=_blank and rel=noopener noreferrer, rejects non-http schemes, and supports create/edit/delete", async () => {
    const initialAnchor = await session.evaluate<{
      href: string | null;
      target: string | null;
      rel: string | null;
      text: string | undefined;
    }>(`(() => {
      const a = document.querySelector('[data-book-companion-link="shortlist-77-1"]');
      return {
        href: a?.getAttribute("href") ?? null,
        target: a?.getAttribute("target") ?? null,
        rel: a?.getAttribute("rel") ?? null,
        text: a?.textContent?.trim(),
      };
    })()`);
    expect(initialAnchor).toEqual({
      href: "https://example.com/piranesi-interview",
      target: "_blank",
      rel: "noopener noreferrer",
      text: "Author Interview",
    });

    const toggleSelector = '[data-book-companion-link-toggle="shortlist-77"]';
    const closedWithLinksText = await session.evaluate<string>(
      `document.querySelector(${JSON.stringify(toggleSelector)})?.textContent?.trim() ?? ""`,
    );
    const closedWithLinksAx = await session.getAxSummary(toggleSelector);
    expect(closedWithLinksText).toBe("Edit companion links");
    expect(closedWithLinksAx.role).toBe("button");
    expect(closedWithLinksAx.name).toBe("Edit companion links for Piranesi");
    expect(closedWithLinksAx.name?.startsWith(closedWithLinksText)).toBe(true);

    // Open editor
    await session.evaluate(
      `document.querySelector('[data-book-companion-link-toggle="shortlist-77"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-companion-link-form="shortlist-77"]'))`,
        ),
      )
      .toBe(true);

    const openToggleText = await session.evaluate<string>(
      `document.querySelector(${JSON.stringify(toggleSelector)})?.textContent?.trim() ?? ""`,
    );
    const openToggleAx = await session.getAxSummary(toggleSelector);
    expect(openToggleText).toBe("Close");
    expect(openToggleAx.name).toBe("Close companion links for Piranesi");
    expect(openToggleAx.name?.startsWith(openToggleText)).toBe(true);

    // Attempt to save javascript: URL -> blocked with alert
    await session.evaluate(`(() => {
      const title = document.querySelector('[data-book-companion-link-title="shortlist-77"]');
      title.value = "Bad Script";
      title.dispatchEvent(new Event("input", { bubbles: true }));
      const url = document.querySelector('[data-book-companion-link-url="shortlist-77"]');
      url.value = "javascript:alert(1)";
      url.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector('[data-book-companion-link-save="shortlist-77"]').click();
    })()`);

    await expect
      .poll(() =>
        session.evaluate(
          `document.querySelector('[data-book-companion-link-error="shortlist-77"]')?.textContent?.trim()`,
        ),
      )
      .toContain("http:// or https://");

    // Save a valid https link
    await session.evaluate(`(() => {
      const title = document.querySelector('[data-book-companion-link-title="shortlist-77"]');
      title.value = "Reading Guide";
      title.dispatchEvent(new Event("input", { bubbles: true }));
      const url = document.querySelector('[data-book-companion-link-url="shortlist-77"]');
      url.value = "https://example.org/piranesi-guide";
      url.dispatchEvent(new Event("input", { bubbles: true }));
      const note = document.querySelector('[data-book-companion-link-note="shortlist-77"]');
      note.value = "Book club questions.";
      note.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector('[data-book-companion-link-save="shortlist-77"]').click();
    })()`);

    await expect
      .poll(() =>
        session.evaluate(
          `document.querySelector('[data-book-companion-link="shortlist-77-2"]')?.getAttribute("href")`,
        ),
      )
      .toBe("https://example.org/piranesi-guide");

    // Re-open editor, edit link #2, then delete link #1
    await session.evaluate(
      `document.querySelector('[data-book-companion-link-toggle="shortlist-77"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-companion-link-edit="shortlist-77-2"]'))`,
        ),
      )
      .toBe(true);

    await session.evaluate(
      `document.querySelector('[data-book-companion-link-edit="shortlist-77-2"]').click()`,
    );
    await session.evaluate(`(() => {
      const title = document.querySelector('[data-book-companion-link-title="shortlist-77"]');
      title.value = "Updated Reading Guide";
      title.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector('[data-book-companion-link-save="shortlist-77"]').click();
    })()`);

    await expect
      .poll(() =>
        session.evaluate(
          `document.querySelector('[data-book-companion-link="shortlist-77-2"]')?.textContent?.trim()`,
        ),
      )
      .toBe("Updated Reading Guide");

    // Open editor and delete link #1
    await session.evaluate(
      `document.querySelector('[data-book-companion-link-toggle="shortlist-77"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-companion-link-delete="shortlist-77-1"]'))`,
        ),
      )
      .toBe(true);

    await session.evaluate(
      `document.querySelector('[data-book-companion-link-delete="shortlist-77-1"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `document.querySelectorAll('[data-book-companion-link]').length`,
        ),
      )
      .toBe(1);

    // Escape closes editor and restores focus to toggle button
    await session.evaluate(`(() => {
      const input = document.querySelector('[data-book-companion-link-title="shortlist-77"]');
      input.focus();
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true, cancelable: true }));
    })()`);

    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-companion-link-form="shortlist-77"]'))`,
        ),
      )
      .toBe(false);
    expect(
      await session.evaluate(
        `document.activeElement?.getAttribute("data-book-companion-link-toggle")`,
      ),
    ).toBe("shortlist-77");

    // Delete remaining link #2 and verify closed-without-links accessible name matches visible text
    await session.evaluate(
      `document.querySelector('[data-book-companion-link-toggle="shortlist-77"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-companion-link-delete="shortlist-77-2"]'))`,
        ),
      )
      .toBe(true);
    await session.evaluate(
      `document.querySelector('[data-book-companion-link-delete="shortlist-77-2"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `document.querySelectorAll('[data-book-companion-link]').length`,
        ),
      )
      .toBe(0);
    await session.evaluate(
      `document.querySelector('[data-book-companion-link-toggle="shortlist-77"]').click()`,
    );
    await expect
      .poll(() =>
        session.evaluate(
          `Boolean(document.querySelector('[data-book-companion-link-form="shortlist-77"]'))`,
        ),
      )
      .toBe(false);

    const closedWithoutLinksText = await session.evaluate<string>(
      `document.querySelector(${JSON.stringify(toggleSelector)})?.textContent?.trim() ?? ""`,
    );
    const closedWithoutLinksAx = await session.getAxSummary(toggleSelector);
    expect(closedWithoutLinksText).toBe("Companion links");
    expect(closedWithoutLinksAx.name).toBe("Companion links for Piranesi");
    expect(closedWithoutLinksAx.name?.startsWith(closedWithoutLinksText)).toBe(true);
  });
});
