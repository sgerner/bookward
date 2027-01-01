import { describe, expect, it } from "vitest";
import {
  defaultCustomFieldFilterOperator,
  matchesCustomFieldFilter,
  normalizeCustomFieldBookValuesIndex,
  normalizeCustomFieldDefinitions,
  normalizeCustomFieldFilterOperator,
  normalizeCustomFieldValues,
  normalizeSavedCustomFieldFilter,
  parseSelectOptionsInput,
  type CustomFieldDefinition,
} from "./custom-fields.js";
import { formatMatchedFieldLabel } from "./library-search.js";

const DEFS: CustomFieldDefinition[] = [
  {
    id: 1,
    slug: "gift_giver",
    label: "Gift giver",
    field_type: "text",
    options: [],
    sort_order: 0,
    created_at: "",
    updated_at: "",
  },
  {
    id: 2,
    slug: "signed_copy",
    label: "Signed copy",
    field_type: "boolean",
    options: [],
    sort_order: 1,
    created_at: "",
    updated_at: "",
  },
  {
    id: 3,
    slug: "printing_number",
    label: "Printing number",
    field_type: "number",
    options: [],
    sort_order: 2,
    created_at: "",
    updated_at: "",
  },
  {
    id: 4,
    slug: "signed_date",
    label: "Signed date",
    field_type: "date",
    options: [],
    sort_order: 3,
    created_at: "",
    updated_at: "",
  },
  {
    id: 5,
    slug: "book_club",
    label: "Book club",
    field_type: "select",
    options: ["January 2026", "March 2026"],
    sort_order: 4,
    created_at: "",
    updated_at: "",
  },
];

describe("custom-fields helpers", () => {
  it("normalizes definitions sorted by sort_order and id", () => {
    const normalized = normalizeCustomFieldDefinitions([
      { id: 2, slug: "b", label: "B", field_type: "boolean", sort_order: 1 },
      { id: 1, slug: "a", label: "A", field_type: "text", sort_order: 0 },
      { id: 3, slug: "bad", label: "Bad", field_type: "unknown", sort_order: 2 },
    ]);
    expect(normalized.map((d) => d.slug)).toEqual(["a", "b"]);
  });

  it("normalizes typed values and preserves false and 0", () => {
    expect(
      normalizeCustomFieldValues({
        signed_copy: false,
        printing_number: 0,
        gift_giver: "Aunt Claire",
        ignored_null: null,
      }),
    ).toEqual({
      signed_copy: false,
      printing_number: 0,
      gift_giver: "Aunt Claire",
    });
  });

  it("normalizes book values index", () => {
    const idx = normalizeCustomFieldBookValuesIndex({
      candidates: { "42": { signed_copy: true } },
      reads: { "7": { book_club: "March 2026" } },
    });
    expect(idx.candidates["42"]).toEqual({ signed_copy: true });
    expect(idx.reads["7"]).toEqual({ book_club: "March 2026" });
  });

  it("filters books accurately across all five custom field types", () => {
    const values = {
      gift_giver: "Aunt Claire",
      signed_copy: true,
      printing_number: 2,
      signed_date: "2026-03-14",
      book_club: "March 2026",
    };

    expect(matchesCustomFieldFilter(values, DEFS[0], "claire")).toBe(true);
    expect(matchesCustomFieldFilter(values, DEFS[0], "bob")).toBe(false);

    expect(matchesCustomFieldFilter(values, DEFS[1], "true")).toBe(true);
    expect(matchesCustomFieldFilter(values, DEFS[1], "false")).toBe(false);

    expect(matchesCustomFieldFilter(values, DEFS[2], "2")).toBe(true);
    expect(matchesCustomFieldFilter(values, DEFS[2], "3")).toBe(false);

    expect(matchesCustomFieldFilter(values, DEFS[3], "2026-03-14")).toBe(true);
    expect(matchesCustomFieldFilter(values, DEFS[3], "2026-03-15")).toBe(false);

    expect(matchesCustomFieldFilter(values, DEFS[4], "March 2026")).toBe(true);
    expect(matchesCustomFieldFilter(values, DEFS[4], "January 2026")).toBe(false);
  });

  it("parses and deduplicates select options from lines and commas", () => {
    expect(
      parseSelectOptionsInput("March 2026\nApril 2026, march 2026\n  May 2026 "),
    ).toEqual(["March 2026", "April 2026", "May 2026"]);
  });

  it("formats custom_field search matched_field labels", () => {
    expect(
      formatMatchedFieldLabel({
        kind: "candidate",
        matched_field: "custom_field:Gift giver",
        subtitle: "Author",
      }),
    ).toBe("Gift giver");
  });

  it("normalizes saved custom field filter field/operator/value and supports text eq vs contains", () => {
    expect(defaultCustomFieldFilterOperator("text")).toBe("contains");
    expect(defaultCustomFieldFilterOperator("boolean")).toBe("eq");
    expect(normalizeCustomFieldFilterOperator(" CONTAINS ")).toBe("contains");
    expect(normalizeCustomFieldFilterOperator("invalid", "text")).toBe(
      "contains",
    );
    expect(normalizeCustomFieldFilterOperator("invalid", "number")).toBe("eq");

    expect(
      normalizeSavedCustomFieldFilter({
        field: "  Signed_Copy ",
        operator: "EQ",
        value: true,
      }),
    ).toEqual({
      field: "signed_copy",
      operator: "eq",
      value: "true",
    });
    expect(
      normalizeSavedCustomFieldFilter({
        field: "gift_giver",
        operator: "contains",
        value: "  Alice ",
      }),
    ).toEqual({
      field: "gift_giver",
      operator: "contains",
      value: "Alice",
    });
    expect(
      normalizeSavedCustomFieldFilter({
        field: "gift_giver",
        operator: "contains",
        value: "   ",
      }),
    ).toBeUndefined();

    const values = { gift_giver: "Aunt Claire" };
    expect(matchesCustomFieldFilter(values, DEFS[0], "claire", "contains")).toBe(
      true,
    );
    expect(matchesCustomFieldFilter(values, DEFS[0], "claire", "eq")).toBe(
      false,
    );
    expect(
      matchesCustomFieldFilter(values, DEFS[0], "  aunt claire ", "eq"),
    ).toBe(true);
  });
});
