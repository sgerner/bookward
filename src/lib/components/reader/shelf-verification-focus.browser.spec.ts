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

describe("shelf on-loan indicator for holds and loans in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_shelf_loan_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_ShelfLoanHost.svelte": `
          <script lang="ts">
            import BookShelfAcquisitionControls from "./BookShelfAcquisitionControls.svelte";
            import type { BookLoan } from "#lib/book-loans.js";

            let holdLoan = $state<BookLoan>({
              id: 1,
              candidate_id: 101,
              read_id: null,
              direction: "hold",
              counterparty: "Seattle Public Library",
              loaned_at: "2026-06-01",
              due_at: null,
              returned_at: null,
              note: "",
              hold_status: "waiting",
              queue_position: 3,
            });

            const lentLoan: BookLoan = {
              id: 2,
              candidate_id: 102,
              read_id: null,
              direction: "lent",
              counterparty: "Sam",
              loaned_at: "2026-06-02",
              due_at: "2026-06-20",
              returned_at: null,
              note: "",
            };

            const borrowedLoan: BookLoan = {
              id: 3,
              candidate_id: 103,
              read_id: null,
              direction: "borrowed",
              counterparty: "Central Library",
              loaned_at: "2026-06-03",
              due_at: "2026-06-24",
              returned_at: null,
              note: "",
            };
          </script>

          <button
            type="button"
            data-test-checkout-hold
            onclick={() => {
              holdLoan = {
                ...holdLoan,
                direction: "borrowed",
                hold_status: null,
                queue_position: null,
              };
            }}
          >
            Checkout hold
          </button>

          <BookShelfAcquisitionControls
            itemId={101}
            scope="shortlist"
            bookTitle="Piranesi"
            activeLoan={holdLoan}
            onSave={async () => true}
          />
          <BookShelfAcquisitionControls
            itemId={102}
            scope="shortlist"
            bookTitle="The Dispossessed"
            activeLoan={lentLoan}
            onSave={async () => true}
          />
          <BookShelfAcquisitionControls
            itemId={103}
            scope="shortlist"
            bookTitle="The Left Hand of Darkness"
            activeLoan={borrowedLoan}
            onSave={async () => true}
          />
        `,
        "src/lib/components/reader/__virtual_shelf_loan_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_ShelfLoanHost.svelte";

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

  it("hides shelf loan badge for holds, shows lent and borrowed badges, and appears after hold checkout", async () => {
    const initial = await session.evaluate<{
      holdIndicator: string | null;
      lentIndicator: string | null;
      borrowedIndicator: string | null;
    }>(`(() => ({
      holdIndicator: document.querySelector('[data-shelf-on-loan-indicator="shortlist-101"]')?.textContent?.trim() ?? null,
      lentIndicator: document.querySelector('[data-shelf-on-loan-indicator="shortlist-102"]')?.textContent?.trim() ?? null,
      borrowedIndicator: document.querySelector('[data-shelf-on-loan-indicator="shortlist-103"]')?.textContent?.trim() ?? null,
    }))()`);

    expect(initial.holdIndicator).toBeNull();
    expect(initial.lentIndicator).toBe("On loan to Sam");
    expect(initial.borrowedIndicator).toBe("Borrowed from Central Library");

    await session.evaluate(
      `document.querySelector('[data-test-checkout-hold]')?.click()`,
    );

    await expect
      .poll(
        () =>
          session.evaluate<string | null>(
            `document.querySelector('[data-shelf-on-loan-indicator="shortlist-101"]')?.textContent?.trim() ?? null`,
          ),
        { timeout: 5_000 },
      )
      .toBe("Borrowed from Seattle Public Library");
  });
});
