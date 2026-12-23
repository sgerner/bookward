import { describe, expect, it } from "vitest";
import {
  BOOK_RELATIONSHIP_OPTIONS,
  filterLinkableBooks,
  getInverseRelationshipType,
  getRelationshipLabel,
  normalizeBookRelationships,
  parsePositiveRouteId,
  resolveRelationshipsForBook,
  type LinkableBookOption,
} from "./book-relationships.js";

describe("book-relationships helper", () => {
  it("maps every canonical relationship type to its inverse and human label", () => {
    expect(BOOK_RELATIONSHIP_OPTIONS.map((o) => o.value)).toEqual([
      "contains",
      "companion",
      "prequel",
      "retelling",
      "adaptation",
      "references",
    ]);

    expect(getInverseRelationshipType("contains")).toBe("contained_in");
    expect(getInverseRelationshipType("companion")).toBe("companion_to");
    expect(getInverseRelationshipType("prequel")).toBe("sequel_or_follows");
    expect(getInverseRelationshipType("retelling")).toBe("retold_by");
    expect(getInverseRelationshipType("adaptation")).toBe("adapted_by");
    expect(getInverseRelationshipType("references")).toBe("referenced_by");

    expect(getRelationshipLabel("contains")).toBe("Contains");
    expect(getRelationshipLabel("contained_in")).toBe("Contained in");
    expect(getRelationshipLabel("sequel_or_follows")).toBe("Follows");
    expect(getRelationshipLabel("prequel")).toBe("Prequel to");
    expect(getRelationshipLabel("retold_by")).toBe("Retold by");
    expect(getRelationshipLabel("adapted_by")).toBe("Adapted by");
    expect(getRelationshipLabel("referenced_by")).toBe("Referenced by");
  });

  it("normalizes relationship records and computes outgoing/incoming perspectives", () => {
    const records = normalizeBookRelationships([
      {
        id: 10,
        relationship_type: "contains",
        inverse_type: "contained_in",
        note: "Volume 1",
        created_at: "2026-04-01T00:00:00Z",
        updated_at: "2026-04-01T00:00:00Z",
        source: {
          book_type: "read",
          candidate_id: null,
          read_id: 5,
          title: "His Dark Materials Omnibus",
          author: "Philip Pullman",
          status: "read",
        },
        target: {
          book_type: "candidate",
          candidate_id: 12,
          read_id: null,
          title: "The Golden Compass",
          author: "Philip Pullman",
          status: "saved",
        },
      },
      // Invalid entry should be skipped cleanly
      {
        id: -1,
        relationship_type: "invalid",
      },
    ]);

    expect(records).toHaveLength(1);

    const onOmnibus = resolveRelationshipsForBook(records, {
      kind: "read",
      id: 5,
      title: "His Dark Materials Omnibus",
    });
    expect(onOmnibus).toHaveLength(1);
    expect(onOmnibus[0]).toMatchObject({
      id: 10,
      direction: "outgoing",
      display_type: "contains",
      display_label: "Contains",
      note: "Volume 1",
    });
    expect(onOmnibus[0].related_book.title).toBe("The Golden Compass");

    const onNovel = resolveRelationshipsForBook(records, {
      kind: "candidate",
      id: 12,
      title: "The Golden Compass",
    });
    expect(onNovel).toHaveLength(1);
    expect(onNovel[0]).toMatchObject({
      id: 10,
      direction: "incoming",
      display_type: "contained_in",
      display_label: "Contained in",
      note: "Volume 1",
    });
    expect(onNovel[0].related_book.title).toBe("His Dark Materials Omnibus");
  });

  it("filters linkable books excluding self and matching title or author", () => {
    const books: LinkableBookOption[] = [
      {
        kind: "read",
        id: 1,
        title: "The Odyssey",
        author: "Homer",
        status: "read",
      },
      {
        kind: "candidate",
        id: 2,
        title: "Circe",
        author: "Madeline Miller",
        status: "saved",
      },
      {
        kind: "candidate",
        id: 3,
        title: "The Song of Achilles",
        author: "Madeline Miller",
        status: "saved",
      },
    ];

    const results = filterLinkableBooks(
      books,
      { kind: "candidate", id: 2, title: "Circe" },
      "miller",
    );
    expect(results).toHaveLength(1);
    expect(results[0].id).toBe(3);
  });

  it("validates positive route IDs", () => {
    expect(parsePositiveRouteId("42", "Relationship ID")).toEqual({
      ok: true,
      value: 42,
    });
    expect(parsePositiveRouteId("0", "Relationship ID").ok).toBe(false);
    expect(parsePositiveRouteId("abc", "Relationship ID").ok).toBe(false);
  });
});
