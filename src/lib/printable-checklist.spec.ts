import { describe, expect, it, vi } from "vitest";
import {
  buildCustomListChecklistItems,
  buildShortlistChecklistItems,
  CHECKLIST_COPY_FAILURE_MESSAGE,
  copyChecklistMarkdown,
  createChecklistPrintController,
  formatChecklistLine,
  formatChecklistMarkdown,
  formatShortlistFilterSummary,
  resolveChecklistIsbn,
} from "./printable-checklist";
import type { CustomListItem } from "./custom-lists";
import type { PageBook } from "./server/recommendations";

function makePageBook(overrides: Partial<PageBook> = {}): PageBook {
  return {
    id: 1,
    recommendation_run_id: "run-1",
    title: "The Left Hand of Darkness",
    author: "Ursula K. Le Guin",
    cover_url: "",
    source_url: "",
    source_id: null,
    source_name: null,
    source_enabled: true,
    quality_status: null,
    published_on: "1969",
    published_kind: "year",
    first_publication_year: 1969,
    page_count: 304,
    genres: ["Science Fiction"],
    series_label: "Hainish Cycle #4",
    series_name: "Hainish Cycle",
    series_volume: "4",
    is_standalone: false,
    series_continuation: false,
    series_context: null,
    known_author: true,
    score: 92,
    metadata_confidence: 1,
    synopsis: "A classic sci-fi novel.",
    explanation: [],
    reason: "",
    status: "saved",
    isbn13: "9780441478125",
    isbn10: "0441478123",
    note: "Private gift idea note",
    content_warnings: null,
    matched_content_warnings: [],
    matched_personal_labels: [],
    tags: ["bookstore"],
    owned: false,
    book_format: "print",
    narrator: null,
    translator: null,
    publisher: null,
    imprint: null,
    audio_minutes: null,
    shelf_location: "Bedroom shelf",
    acquisition_source: "Independent shop",
    acquired_at: "2026-01-01",
    purchase_price: "$18.99",
    recommended_by: "Alex",
    moods: [],
    pace: null,
    copy_condition: null,
    inventory_status: null,
    last_verified_at: null,
    awards: [],
    original_language: null,
    country: null,
    setting_places: [],
    setting_periods: [],
    active_loan: {
      id: 9,
      candidate_id: 1,
      read_id: null,
      direction: "lent",
      counterparty: "Jordan",
      loaned_at: "2026-02-01",
      due_at: "2026-03-01",
      returned_at: null,
      note: "Return before trip",
    },
    saved_at: "2026-01-02",
    shortlist_position: 1,
    dnf_reason: null,
    affects_taste: null,
    ...overrides,
  };
}

function makeCustomListItem(
  overrides: Partial<CustomListItem> = {},
): CustomListItem {
  return {
    id: 10,
    list_id: 1,
    book_type: "candidate",
    candidate_id: 101,
    read_id: null,
    position: 1,
    note: "Ask at indie bookstore",
    title: "The Dispossessed",
    author: "Ursula K. Le Guin",
    status: "saved",
    rating: 5,
    read_at: "2026-01-10",
    cover_url: "",
    isbn13: "9780061054884",
    isbn10: "0061054887",
    isbn: "9780061054884",
    book_format: "print",
    created_at: "2026-01-01",
    updated_at: "2026-01-01",
    ...overrides,
  };
}

describe("printable-checklist helpers", () => {
  it("resolves preferred ISBN in order isbn13 -> isbn10 -> isbn", () => {
    expect(
      resolveChecklistIsbn({
        isbn13: "9780441478125",
        isbn10: "0441478123",
        isbn: "fallback",
      }),
    ).toBe("9780441478125");
    expect(
      resolveChecklistIsbn({ isbn13: " ", isbn10: "0441478123", isbn: null }),
    ).toBe("0441478123");
    expect(
      resolveChecklistIsbn({ isbn13: null, isbn10: null, isbn: "0061054887" }),
    ).toBe("0061054887");
    expect(resolveChecklistIsbn({ isbn13: null, isbn10: null, isbn: "" })).toBe(
      "",
    );
  });

  it("projects shortlist books while excluding owned books and private fields by default", () => {
    const books = [
      makePageBook({ id: 1, title: "Unowned Book", owned: false }),
      makePageBook({
        id: 2,
        title: "Owned Book",
        owned: true,
        purchase_price: "$24.00",
      }),
    ];

    const defaultItems = buildShortlistChecklistItems(books);
    expect(defaultItems).toHaveLength(2);
    expect(defaultItems[0].note).toBeNull();
    expect(JSON.stringify(defaultItems)).not.toContain("$18.99");
    expect(JSON.stringify(defaultItems)).not.toContain("Jordan");
    expect(JSON.stringify(defaultItems)).not.toContain("Independent shop");
    expect(JSON.stringify(defaultItems)).not.toContain("Private gift idea note");

    const filteredWithNotes = buildShortlistChecklistItems(books, {
      excludeOwned: true,
      includeNotes: true,
    });
    expect(filteredWithNotes).toHaveLength(1);
    expect(filteredWithNotes[0].title).toBe("Unowned Book");
    expect(filteredWithNotes[0].note).toBe("Private gift idea note");
  });

  it("projects personal list items in order and omits ratings and notes unless opted in", () => {
    const listItems = [
      makeCustomListItem({ id: 10, position: 1, rating: 5 }),
      makeCustomListItem({
        id: 11,
        position: 2,
        title: "Piranesi",
        author: "Susanna Clarke",
        isbn13: null,
        isbn10: "163557563X",
        isbn: "163557563X",
        book_format: "ebook",
        note: "Gift for Sam",
      }),
    ];

    const withoutNotes = buildCustomListChecklistItems(listItems);
    expect(withoutNotes.map((i) => i.position)).toEqual([1, 2]);
    expect(withoutNotes[0].note).toBeNull();
    expect(JSON.stringify(withoutNotes)).not.toContain("rating");
    expect(JSON.stringify(withoutNotes)).not.toContain("Gift for Sam");

    const withNotes = buildCustomListChecklistItems(listItems, {
      includeNotes: true,
    });
    expect(withNotes[0].note).toBe("Ask at indie bookstore");
    expect(withNotes[1].note).toBe("Gift for Sam");
  });

  it("formats plain-text Markdown checklist lines and document", () => {
    const line = formatChecklistLine({
      id: 1,
      title: "The Dispossessed",
      author: "Ursula K. Le Guin",
      isbn13: "9780061054884",
      seriesLabel: "Hainish Cycle #5",
      bookFormat: "print",
      note: "Check paperback edition",
    });
    expect(line).toBe(
      "- [ ] The Dispossessed - Ursula K. Le Guin (9780061054884) [Hainish Cycle #5 · Print]",
    );

    const md = formatChecklistMarkdown({
      heading: "Bookstore Trip",
      filterSummary: "Sorted by Best match · Excluding owned books",
      items: [
        {
          id: 1,
          title: "The Dispossessed",
          author: "Ursula K. Le Guin",
          isbn13: "9780061054884",
          note: "Check paperback edition",
        },
      ],
      includeNotes: true,
    });
    expect(md).toContain("# Bookstore Trip");
    expect(md).toContain("_Sorted by Best match · Excluding owned books_");
    expect(md).toContain(
      "- [ ] The Dispossessed - Ursula K. Le Guin (9780061054884)",
    );
    expect(md).toContain("  - Note: Check paperback edition");
  });

  it("summarizes shortlist filters clearly", () => {
    const summary = formatShortlistFilterSummary({
      sort: "title",
      genre: "Fantasy",
      tag: "bookstore",
      excludeOwned: true,
      bookFormat: "print",
    });
    expect(summary).toContain("Sorted by Title A–Z");
    expect(summary).toContain("Genre: Fantasy");
    expect(summary).toContain("Tag: bookstore");
    expect(summary).toContain("Excluding owned books");
    expect(summary).toContain("Format: Print");
  });

  it("omits default filters and does not print private filter values", () => {
    expect(
      formatShortlistFilterSummary({
        sort: "title",
        seriesMode: "all",
        authorFamiliarity: "all",
        releaseStatus: "all",
      }),
    ).toBe("Sorted by Title A–Z");

    const summary = formatShortlistFilterSummary({
      sort: "title",
      publishedAfter: 1990,
      publishedBefore: 2000,
      shelfLocation: "Bedroom",
      recommendedBy: "Sam",
    });
    expect(summary).toBe(
      "Sorted by Title A–Z · Published from 1990 · Published to 2000 · More filters applied",
    );
  });

  it("copies checklist markdown via clipboard and handles failures", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    const ok = await copyChecklistMarkdown("- [ ] Book - Author", 1, {
      writeText,
    });
    expect(ok).toEqual({
      error: false,
      message: "Copied 1 book as a Markdown checklist.",
    });
    expect(writeText).toHaveBeenCalledWith("- [ ] Book - Author");

    const missingClipboard = await copyChecklistMarkdown(
      "- [ ] Book - Author",
      1,
      undefined,
    );
    expect(missingClipboard).toEqual({
      error: true,
      message: CHECKLIST_COPY_FAILURE_MESSAGE,
    });

    const rejected = await copyChecklistMarkdown("- [ ] Book - Author", 2, {
      writeText: vi.fn().mockRejectedValue(new Error("denied")),
    });
    expect(rejected).toEqual({
      error: true,
      message: CHECKLIST_COPY_FAILURE_MESSAGE,
    });
  });

  it("activates checklist print mode and stays active until afterprint", async () => {
    vi.useFakeTimers();
    try {
      const states: boolean[] = [];
      const listeners = new Map<string, Set<EventListener>>();
      let printCalls = 0;

      const fakeWindow = {
        print: () => {
          printCalls += 1;
        },
        addEventListener: (type: string, cb: EventListener) => {
          const set = listeners.get(type) ?? new Set();
          set.add(cb);
          listeners.set(type, set);
        },
        removeEventListener: (type: string, cb: EventListener) => {
          listeners.get(type)?.delete(cb);
        },
      } as unknown as Pick<
        Window,
        | "print"
        | "addEventListener"
        | "removeEventListener"
      >;

      const controller = createChecklistPrintController({
        setActive: (active) => states.push(active),
        windowObj: fakeWindow,
      });

      await controller.trigger();
      expect(printCalls).toBe(1);
      expect(states.at(-1)).toBe(true);

      // afterprint clears immediately
      for (const cb of listeners.get("afterprint") ?? []) {
        cb(new Event("afterprint"));
      }
      expect(states.at(-1)).toBe(false);

      // No timer: a slow or non-blocking print keeps checklist mode on.
      await controller.trigger();
      vi.advanceTimersByTime(60_000);
      expect(states.at(-1)).toBe(true);
      controller.cleanup();
      expect(states.at(-1)).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });
});
