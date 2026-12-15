import { describe, expect, it } from "vitest";
import {
  BOOKWARD_CSV_TEMPLATE_CONTENT,
  BOOKWARD_CSV_TEMPLATE_FILENAME,
  BOOKWARD_CSV_TEMPLATE_HEADERS,
} from "./csv-template";

describe("Bookward CSV import template", () => {
  it("provides a valid UTF-8 CSV with the expected headers and one example row", () => {
    expect(BOOKWARD_CSV_TEMPLATE_FILENAME).toBe("bookward-import-template.csv");
    expect(BOOKWARD_CSV_TEMPLATE_HEADERS).toEqual([
      "Title",
      "Author",
      "Rating",
      "Status",
      "Date Read",
      "ISBN",
      "Tags",
    ]);

    const lines = BOOKWARD_CSV_TEMPLATE_CONTENT.trimEnd().split("\n");
    expect(lines).toHaveLength(2);
    expect(lines[0]).toBe("Title,Author,Rating,Status,Date Read,ISBN,Tags");

    const exampleCells = lines[1].split(",");
    expect(exampleCells).toHaveLength(BOOKWARD_CSV_TEMPLATE_HEADERS.length);
    expect(exampleCells[0].length).toBeGreaterThan(0);
    expect(exampleCells[1].length).toBeGreaterThan(0);
    expect(Number(exampleCells[2])).toBeGreaterThanOrEqual(1);
    expect(Number(exampleCells[2])).toBeLessThanOrEqual(5);
    expect(exampleCells[3]).toBe("read");
    expect(exampleCells[4]).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    expect(exampleCells[5]).toMatch(/^\d{13}$/);
    expect(exampleCells[6].length).toBeGreaterThan(0);
  });
});
