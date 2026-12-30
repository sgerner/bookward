import { describe, expect, it } from "vitest";
import type { BookCopy } from "./book-copies";
import { computeBookSpendingAnalytics } from "./book-spending";
import {
  buildCopyLabelCells,
  buildValuationSchedule,
  collectActiveOwnedCopies,
  deriveAuthorCutter,
  normalizeCopyLabelColumns,
  normalizeCopyLabelStartPosition,
  resolveSpineLabel,
  UNASSIGNED_SHELF_KEY,
  UNASSIGNED_SHELF_LABEL,
  type PrintableCopySourceItem,
} from "./printable-copy-sheets";

function makeCopy(overrides: Partial<BookCopy> = {}): BookCopy {
  return {
    id: 1,
    candidate_id: null,
    read_id: 10,
    is_primary: true,
    book_format: "print",
    isbn: "9780441478125",
    shelf_location: "Living Room",
    ddc: null,
    lcc: null,
    call_number: null,
    acquisition_source: "Indie shop",
    acquired_at: "2026-01-10",
    purchase_price: "$20.00",
    replacement_value: null,
    copy_condition: "good",
    inventory_status: "present",
    last_verified_at: "2026-04-01",
    disposition_status: null,
    deaccessioned_at: null,
    disposal_proceeds: null,
    note: "Private copy note",
    created_at: "2026-01-10T00:00:00Z",
    updated_at: "2026-01-10T00:00:00Z",
    ...overrides,
  };
}

describe("printable-copy-sheets helpers", () => {
  it("flattens active owned copies, excludes deaccessioned copies, and matches book-spending replacement totals", () => {
    const readItems: PrintableCopySourceItem[] = [
      {
        id: 1,
        title: "The Left Hand of Darkness",
        author: "Ursula K. Le Guin",
        isbn: "9780441478125",
        owned: true,
        book_format: "print",
        active_loan: {
          id: 99,
          candidate_id: null,
          read_id: 1,
          direction: "lent",
          counterparty: "Secret Borrower",
          loaned_at: "2026-02-01",
          due_at: "2026-03-01",
          returned_at: null,
          note: "Private loan note",
        },
        copies: [
          makeCopy({
            id: 101,
            shelf_location: "Living Room",
            replacement_value: "$45.00",
            purchase_price: "$18.00",
            copy_condition: "fine",
            call_number: "SF LEG",
            last_verified_at: "2026-05-01",
          }),
          makeCopy({
            id: 102,
            is_primary: false,
            shelf_location: "living room",
            replacement_value: null,
            purchase_price: "15 EUR",
            copy_condition: "worn",
            ddc: "813.54",
            call_number: null,
            last_verified_at: null,
          }),
          makeCopy({
            id: 103,
            is_primary: false,
            shelf_location: "Living Room",
            replacement_value: "$99.00",
            disposition_status: "sold",
            disposal_proceeds: "$12.00",
          }),
        ],
      },
      {
        id: 2,
        title: "Library Borrowed Book",
        author: "Ted Chiang",
        owned: false,
        purchase_price: "Free",
      },
      {
        id: 3,
        title: "Deaccessioned Legacy Book",
        author: "Someone",
        owned: true,
        disposition_status: "donated",
        replacement_value: "$30.00",
      },
    ];

    const shortlistBooks: PrintableCopySourceItem[] = [
      {
        id: 501,
        title: "Piranesi",
        author: "Susanna Clarke",
        isbn13: "9781635575637",
        owned: true,
        book_format: "print",
        shelf_location: null,
        purchase_price: "$24.50",
        replacement_value: null,
        copy_condition: "good",
        lcc: "PR6103.L365",
        last_verified_at: "2026-06-15",
      },
      {
        id: 502,
        title: "Unowned Shortlist Book",
        author: "N. K. Jemisin",
        owned: false,
      },
    ];

    const copies = collectActiveOwnedCopies(readItems, shortlistBooks);
    expect(copies).toHaveLength(3);

    // Ensure deaccessioned and unowned entries are excluded
    expect(copies.map((c) => c.copyId)).toEqual([101, 102, null]);
    expect(copies[0].conditionLabel).toBe("Fine");
    expect(copies[0].valueSource).toBe("explicit");
    expect(copies[0].formattedValue).toBe("$45.00");

    expect(copies[1].conditionLabel).toBe("Worn");
    expect(copies[1].valueSource).toBe("purchase_fallback");
    expect(copies[1].formattedValue).toBe("€15.00");

    expect(copies[2].title).toBe("Piranesi");
    expect(copies[2].isbn).toBe("9781635575637");
    expect(copies[2].conditionLabel).toBe("Good");
    expect(copies[2].valueSource).toBe("purchase_fallback");
    expect(copies[2].formattedValue).toBe("$24.50");

    // Ensure private loan/copy note strings are never attached to records
    const serialized = JSON.stringify(copies);
    expect(serialized).not.toContain("Secret Borrower");
    expect(serialized).not.toContain("Private loan note");
    expect(serialized).not.toContain("Private copy note");

    const schedule = buildValuationSchedule(copies);
    const analytics = computeBookSpendingAnalytics(readItems, {
      shortlistItems: shortlistBooks,
      shortlistCount: shortlistBooks.length,
      shortlistLoaded: true,
    });

    expect(schedule.totalCopies).toBe(analytics.replacementValue.activeCopyCount);
    expect(schedule.explicitCount).toBe(analytics.replacementValue.explicitCount);
    expect(schedule.fallbackCount).toBe(analytics.replacementValue.fallbackCount);
    expect(schedule.totalsByCurrency).toEqual(
      analytics.replacementValue.totalsByCurrency,
    );

    // Shelf grouping: Living Room (merged case-insensitively) first, Unassigned last
    expect(schedule.groups.map((g) => g.label)).toEqual([
      "Living Room",
      UNASSIGNED_SHELF_LABEL,
    ]);
    expect(schedule.groups[0].copies).toHaveLength(2);
    expect(schedule.groups[0].totalsByCurrency).toEqual([
      {
        currencyKey: "EUR",
        amount: 15,
        formatted: "€15.00",
        pricedCount: 1,
      },
      {
        currencyKey: "USD",
        amount: 45,
        formatted: "$45.00",
        pricedCount: 1,
      },
    ]);
    expect(schedule.groups[1].key).toBe(UNASSIGNED_SHELF_KEY);
    expect(schedule.groups[1].totalsByCurrency).toEqual([
      {
        currencyKey: "USD",
        amount: 24.5,
        formatted: "$24.50",
        pricedCount: 1,
      },
    ]);
  });

  it("resolves spine labels with call_number -> ddc -> lcc -> author cutter fallback", () => {
    const copies = collectActiveOwnedCopies([
      {
        id: 1,
        title: "Custom Call Book",
        author: "Ursula K. Le Guin",
        owned: true,
        call_number: "FIC LEGUIN",
        ddc: "813.54",
        lcc: "PS3562.E42",
      },
      {
        id: 2,
        title: "Dewey Book",
        author: "Susanna Clarke",
        owned: true,
        ddc: "823.92",
        lcc: "PR6103",
      },
      {
        id: 3,
        title: "LCC Book",
        author: "Jemisin, N. K.",
        owned: true,
        lcc: "PS3610.E45",
      },
      {
        id: 4,
        title: "Unclassified Novel",
        author: "Octavia E. Butler",
        owned: true,
      },
    ]);

    expect(resolveSpineLabel(copies[0])).toMatchObject({
      primaryCode: "FIC LEGUIN",
      secondaryCode: "",
    });
    expect(resolveSpineLabel(copies[1])).toMatchObject({
      primaryCode: "823.92",
      secondaryCode: "CLA",
    });
    expect(resolveSpineLabel(copies[2])).toMatchObject({
      primaryCode: "PS3610.E45",
      secondaryCode: "JEM",
    });
    expect(resolveSpineLabel(copies[3])).toMatchObject({
      primaryCode: "BUT",
      secondaryCode: "",
    });
    expect(deriveAuthorCutter("", "Dune")).toBe("DUN");
    expect(deriveAuthorCutter("", "")).toBe("FIC");
  });

  it("generates leading blank offset cells and clamps column/start-position options", () => {
    const copies = collectActiveOwnedCopies([
      { id: 1, title: "Book One", author: "Author A", owned: true },
      { id: 2, title: "Book Two", author: "Author B", owned: true },
    ]);

    const start1 = buildCopyLabelCells(copies, 1);
    expect(start1).toHaveLength(2);
    expect(start1.map((c) => c.kind)).toEqual(["label", "label"]);

    const start4 = buildCopyLabelCells(copies, 4);
    expect(start4).toHaveLength(5);
    expect(start4.map((c) => c.kind)).toEqual([
      "blank",
      "blank",
      "blank",
      "label",
      "label",
    ]);
    expect(start4[3].position).toBe(4);
    expect(start4[4].position).toBe(5);

    expect(normalizeCopyLabelColumns("4")).toBe(4);
    expect(normalizeCopyLabelColumns(99)).toBe(3);
    expect(normalizeCopyLabelStartPosition(0)).toBe(1);
    expect(normalizeCopyLabelStartPosition(-5)).toBe(1);
    expect(normalizeCopyLabelStartPosition(250)).toBe(100);
    expect(normalizeCopyLabelStartPosition("invalid")).toBe(1);
  });
});
