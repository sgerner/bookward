import { describe, expect, it } from "vitest";
import type { BookCopy } from "./book-copies.js";
import type { ShelfAcquisitionMetadata } from "./shelf-acquisition.js";
import {
  METADATA_TAXONOMY_CATEGORIES,
  filterAndSortTaxonomyEntries,
  findTaxonomyMergeTarget,
  formatTaxonomyImpactList,
  formatTaxonomyRenameSummary,
  formatTaxonomyUsageCounts,
  normalizeMetadataTaxonomySummaries,
  normalizeTaxonomyValue,
  parseTaxonomyField,
  parseTaxonomyValuePayload,
  rewriteBookCopiesAcquisitionSource,
  rewriteBookCopyOverrides,
  rewriteNullableStringOverrides,
  rewriteShelfAcquisitionOverrides,
  rewriteTaxonomyFilterValue,
  type MetadataTaxonomyEntry,
} from "./metadata-taxonomy.js";

describe("metadata-taxonomy helpers", () => {
  it("supports all six categories and rejects author or unknown fields", () => {
    expect(METADATA_TAXONOMY_CATEGORIES.map((c) => c.field)).toEqual([
      "publisher",
      "imprint",
      "series",
      "narrator",
      "translator",
      "acquisition_source",
    ]);
    for (const category of METADATA_TAXONOMY_CATEGORIES) {
      expect(parseTaxonomyField(category.field)).toEqual({
        ok: true,
        value: category.field,
      });
    }
    expect(parseTaxonomyField("author").ok).toBe(false);
    expect(parseTaxonomyField("genre").ok).toBe(false);
    expect(parseTaxonomyField("").ok).toBe(false);
  });

  it("normalizes and validates values per category length rules", () => {
    expect(normalizeTaxonomyValue("publisher", "  Tor   Books \t ")).toBe(
      "Tor Books",
    );
    expect(normalizeTaxonomyValue("series", "series: The Expanse ")).toBe(
      "The Expanse",
    );

    expect(
      parseTaxonomyValuePayload("publisher", "   ", "Publisher is required."),
    ).toEqual({ ok: false, message: "Publisher is required." });

    expect(
      parseTaxonomyValuePayload("acquisition_source", "A".repeat(121), "Req")
        .ok,
    ).toBe(false);
    expect(
      parseTaxonomyValuePayload("acquisition_source", "A".repeat(120), "Req")
        .ok,
    ).toBe(true);
    expect(
      parseTaxonomyValuePayload("publisher", "A".repeat(301), "Req").ok,
    ).toBe(false);
  });

  it("filters, sorts, and detects case-insensitive merge targets", () => {
    const entries: MetadataTaxonomyEntry[] = normalizeMetadataTaxonomySummaries([
      { value: "Tor Books", read_count: 5, candidate_count: 1 },
      { value: "Tor", read_count: 2, candidate_count: 0 },
      { value: "Orbit", read_count: 8, candidate_count: 2 },
    ]);

    expect(
      filterAndSortTaxonomyEntries(entries, "", "most-books").map(
        (e) => e.value,
      ),
    ).toEqual(["Orbit", "Tor Books", "Tor"]);
    expect(
      filterAndSortTaxonomyEntries(entries, "", "least-books").map(
        (e) => e.value,
      ),
    ).toEqual(["Tor", "Tor Books", "Orbit"]);
    expect(
      filterAndSortTaxonomyEntries(entries, "", "alphabetical").map(
        (e) => e.value,
      ),
    ).toEqual(["Orbit", "Tor", "Tor Books"]);
    expect(
      filterAndSortTaxonomyEntries(entries, "tor", "most-books").map(
        (e) => e.value,
      ),
    ).toEqual(["Tor Books", "Tor"]);

    const target = findTaxonomyMergeTarget(
      entries,
      "publisher",
      "Tor",
      "tor books",
    );
    expect(target?.value).toBe("Tor Books");
    expect(
      findTaxonomyMergeTarget(entries, "publisher", "Tor", "Tor"),
    ).toBeNull();
  });

  it("formats usage counts, impact lists, and rename summaries", () => {
    const entry = normalizeMetadataTaxonomySummaries([
      {
        value: "Powell's",
        read_count: 2,
        candidate_count: 1,
        copy_count: 1,
        preset_count: 1,
      },
    ])[0];
    expect(formatTaxonomyUsageCounts(entry)).toBe(
      "2 reads · 1 catalog book · 1 copy · 1 saved view",
    );
    expect(formatTaxonomyImpactList(entry)).toBe(
      "2 reads, 1 catalog book, 1 copy, and 1 saved view",
    );
    expect(
      formatTaxonomyRenameSummary({
        field: "acquisition_source",
        from_value: "Powell's",
        to_value: "Powells Books",
        merged: true,
        updated_reads: 2,
        updated_candidates: 1,
        updated_shortlist: 1,
        updated_copies: 1,
        updated_completions: 0,
        updated_entity_notes: 0,
        updated_held_series: 0,
        updated_presets: 1,
        total_updated: 5,
        values: [],
      }),
    ).toBe(
      'Merged "Powell\'s" into "Powells Books" (2 reads, 1 catalog book, 1 copy, and 1 saved view updated).',
    );
  });

  it("rewrites matching active filter values case-insensitively and preserves non-matches", () => {
    expect(rewriteTaxonomyFilterValue("Tor", "Tor", "Tor Books")).toBe(
      "Tor Books",
    );
    expect(rewriteTaxonomyFilterValue("  tor  ", "Tor", "Tor Books")).toBe(
      "Tor Books",
    );
    expect(rewriteTaxonomyFilterValue("tor", "Tor", "Tor")).toBe("Tor");
    expect(rewriteTaxonomyFilterValue("Orbit", "Tor", "Tor Books")).toBe(
      "Orbit",
    );
    expect(rewriteTaxonomyFilterValue("", "Tor", "Tor Books")).toBe("");
    expect(rewriteTaxonomyFilterValue("Tor", "   ", "Tor Books")).toBe("Tor");
  });

  it("rewrites matching nullable string override maps while preserving null and unrelated entries", () => {
    const publisherOverrides: Record<number, string | null> = {
      101: "Tor",
      102: "  tor ",
      103: "Orbit",
      104: null,
    };
    const updatedPublishers = rewriteNullableStringOverrides(
      publisherOverrides,
      "Tor",
      "Tor Books",
    );
    expect(updatedPublishers).toEqual({
      101: "Tor Books",
      102: "Tor Books",
      103: "Orbit",
      104: null,
    });

    const imprintOverrides: Record<number, string | null> = {
      201: "Tordotcom",
      202: null,
    };
    expect(
      rewriteNullableStringOverrides(imprintOverrides, "tordotcom", "Tor.com"),
    ).toEqual({
      201: "Tor.com",
      202: null,
    });

    const narratorOverrides: Record<number, string | null> = {
      301: "Michael Krammer",
      302: "Kate Reading",
    };
    expect(
      rewriteNullableStringOverrides(
        narratorOverrides,
        "Michael Krammer",
        "Michael Kramer",
      ),
    ).toEqual({
      301: "Michael Kramer",
      302: "Kate Reading",
    });

    const translatorOverrides: Record<number, string | null> = {
      401: "Ken Liu",
      402: "Emily Wilson",
    };
    expect(
      rewriteNullableStringOverrides(
        translatorOverrides,
        "  ken liu ",
        "Kenneth Liu",
      ),
    ).toEqual({
      401: "Kenneth Liu",
      402: "Emily Wilson",
    });

    // Returns same reference when no entry matches.
    const unchanged = rewriteNullableStringOverrides(
      translatorOverrides,
      "Nonexistent",
      "Other",
    );
    expect(unchanged).toBe(translatorOverrides);
  });

  it("rewrites matching acquisition_source in shelf acquisition overrides without dropping sibling fields", () => {
    const overrides: Record<number, Partial<ShelfAcquisitionMetadata>> = {
      101: {
        shelf_location: "Living Room > Top",
        acquisition_source: "  powell's ",
        purchase_price: "$18.00",
      },
      102: {
        shelf_location: "Office",
        acquisition_source: "Local Library",
      },
      103: {
        shelf_location: "Bedroom",
        acquisition_source: null,
      },
      104: {
        shelf_location: "Hallway",
      },
    };

    const updated = rewriteShelfAcquisitionOverrides(
      overrides,
      "Powell's",
      "Powell's Books",
    );
    expect(updated).toEqual({
      101: {
        shelf_location: "Living Room > Top",
        acquisition_source: "Powell's Books",
        purchase_price: "$18.00",
      },
      102: overrides[102],
      103: overrides[103],
      104: overrides[104],
    });
    expect(updated[102]).toBe(overrides[102]);
    expect(updated[103]).toBe(overrides[103]);
    expect(updated[104]).toBe(overrides[104]);

    const unchanged = rewriteShelfAcquisitionOverrides(
      overrides,
      "Other Store",
      "New Store",
    );
    expect(unchanged).toBe(overrides);
  });

  it("rewrites matching acquisition_source in book copies and bookCopyOverrides", () => {
    const makeCopy = (
      id: number,
      acquisition_source: string | null,
    ): BookCopy => ({
      id,
      candidate_id: 101,
      read_id: null,
      is_primary: id === 1,
      book_format: "print",
      isbn: null,
      shelf_location: "Main Shelf",
      ddc: null,
      lcc: null,
      call_number: null,
      acquisition_source,
      acquired_at: "2026-02-01",
      purchase_price: null,
      replacement_value: null,
      copy_condition: "fine",
      inventory_status: "present",
      last_verified_at: null,
      disposition_status: null,
      deaccessioned_at: null,
      disposal_proceeds: null,
      note: "",
      created_at: "2026-02-01T00:00:00Z",
      updated_at: "2026-02-01T00:00:00Z",
    });

    const book101Copies = [
      makeCopy(1, "powell's"),
      makeCopy(2, "Public Library"),
      makeCopy(3, null),
    ];
    const book102Copies = [makeCopy(4, "Gift")];

    const rewrittenList = rewriteBookCopiesAcquisitionSource(
      book101Copies,
      "Powell's",
      "Powell's Books",
    );
    expect(rewrittenList.map((c) => c.acquisition_source)).toEqual([
      "Powell's Books",
      "Public Library",
      null,
    ]);
    expect(rewrittenList[1]).toBe(book101Copies[1]);
    expect(rewrittenList[2]).toBe(book101Copies[2]);
    expect(
      rewriteBookCopiesAcquisitionSource(book102Copies, "Powell's", "Powell's Books"),
    ).toBe(book102Copies);

    const copyOverrides: Record<number, BookCopy[]> = {
      101: book101Copies,
      102: book102Copies,
    };
    const updatedOverrides = rewriteBookCopyOverrides(
      copyOverrides,
      "Powell's",
      "Powell's Books",
    );
    expect(updatedOverrides[101].map((c) => c.acquisition_source)).toEqual([
      "Powell's Books",
      "Public Library",
      null,
    ]);
    expect(updatedOverrides[102]).toBe(book102Copies);
    expect(
      rewriteBookCopyOverrides(copyOverrides, "Unmatched", "Renamed"),
    ).toBe(copyOverrides);
  });
});
