import { describe, expect, it } from "vitest";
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
});
