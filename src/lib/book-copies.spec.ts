import { describe, expect, it } from "vitest";
import {
  MAX_COPY_ISBN_LENGTH,
  MAX_COPY_NOTE_LENGTH,
  normalizeBookCopies,
  normalizeBookCopy,
  parseBookCopyPayload,
} from "./book-copies.js";

describe("book-copies helpers", () => {
  it("normalizes valid copy records and sorts primary copies first", () => {
    const copies = normalizeBookCopies([
      {
        id: 2,
        read_id: 10,
        candidate_id: null,
        is_primary: false,
        book_format: "audiobook",
        isbn: "9780143127741",
        shelf_location: "Audio Library",
        acquisition_source: "Audible",
        acquired_at: "2025-02-01",
        purchase_price: "$14.99",
        copy_condition: "good",
        inventory_status: "present",
        last_verified_at: "2025-02-10",
        note: "Unabridged",
        created_at: "2025-02-01T00:00:00Z",
        updated_at: "2025-02-01T00:00:00Z",
      },
      {
        id: 1,
        read_id: 10,
        candidate_id: null,
        is_primary: true,
        book_format: "print",
        isbn: "9780143127741",
        shelf_location: "Living Room",
        acquisition_source: "Indie Bookstore",
        acquired_at: "2024-01-15",
        purchase_price: "$28.00",
        copy_condition: "fine",
        inventory_status: "present",
        last_verified_at: "2025-01-01",
        note: "Signed first edition",
        created_at: "2024-01-15T00:00:00Z",
        updated_at: "2024-01-15T00:00:00Z",
      },
    ]);

    expect(copies).toHaveLength(2);
    expect(copies[0]?.id).toBe(1);
    expect(copies[0]?.is_primary).toBe(true);
    expect(copies[0]?.book_format).toBe("print");
    expect(copies[1]?.id).toBe(2);
    expect(copies[1]?.book_format).toBe("audiobook");
  });

  it("drops malformed copy records during normalization", () => {
    expect(normalizeBookCopy(null)).toBeNull();
    expect(normalizeBookCopy({ id: 0 })).toBeNull();
    expect(normalizeBookCopies([{ id: -1 }, { id: "abc" }])).toEqual([]);
  });

  it("validates copy payloads using existing field limits and enums", () => {
    const valid = parseBookCopyPayload({
      book_format: "ebook",
      isbn: " 978-0-14-312774-1 ",
      shelf_location: "  Kindle ",
      acquisition_source: "Kobo",
      acquired_at: "2025-03-10",
      purchase_price: "$9.99",
      copy_condition: "fine",
      inventory_status: "present",
      last_verified_at: "2025-03-11",
      note: "  Annotated edition  ",
      is_primary: true,
    });
    expect(valid.ok).toBe(true);
    if (valid.ok) {
      expect(valid.value.book_format).toBe("ebook");
      expect(valid.value.isbn).toBe("978-0-14-312774-1");
      expect(valid.value.shelf_location).toBe("Kindle");
      expect(valid.value.note).toBe("Annotated edition");
      expect(valid.value.is_primary).toBe(true);
    }

    const badFormat = parseBookCopyPayload({ book_format: "scroll" });
    expect(badFormat.ok).toBe(false);

    const badIsbn = parseBookCopyPayload({
      isbn: "x".repeat(MAX_COPY_ISBN_LENGTH + 1),
    });
    expect(badIsbn.ok).toBe(false);

    const badNote = parseBookCopyPayload({
      note: "n".repeat(MAX_COPY_NOTE_LENGTH + 1),
    });
    expect(badNote.ok).toBe(false);

    const badCondition = parseBookCopyPayload({ copy_condition: "mint" });
    expect(badCondition.ok).toBe(false);

    const badStatus = parseBookCopyPayload({ inventory_status: "burned" });
    expect(badStatus.ok).toBe(false);
  });
});
