import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("shelf verification focus in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_shelf_focus_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_ShelfFocusHost.svelte": `
          <script lang="ts">
            import BookShelfAcquisitionControls from "./BookShelfAcquisitionControls.svelte";

            let books = $state([1, 2]);
          </script>

          <select data-shortlist-inventory-filter aria-label="Verification"><option>Unverified</option></select>
          {#each books as id (id)}
            <BookShelfAcquisitionControls
              itemId={id}
              scope="shortlist"
              bookTitle={"Book " + id}
              onSave={async () => {
                books = books.filter((book) => book !== id);
                return true;
              }}
            />
          {/each}
        `,
        "src/lib/components/reader/__virtual_shelf_focus_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_ShelfFocusHost.svelte";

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

  const verify = (id: number) => `
    (() => {
      const button = document.querySelector('[data-verify-present="shortlist-${id}"]');
      button.focus();
      button.click();
    })()
  `;

  const focused = (check: string) =>
    expect
      .poll(() => session.evaluate(`Boolean(${check})`), { timeout: 5_000 })
      .toBe(true);

  it("moves focus to the next card, then to the filter", async () => {
    await session.evaluate(verify(1));
    await focused(
      `document.activeElement?.dataset.verifyPresent === "shortlist-2"`,
    );
    await session.evaluate(verify(2));
    await focused(
      `document.activeElement?.hasAttribute("data-shortlist-inventory-filter")`,
    );
    expect(
      await session.evaluate(`document.querySelectorAll("button").length`),
    ).toBe(0);
  });
});
