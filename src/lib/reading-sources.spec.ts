import { describe, expect, it } from "vitest";
import {
  formatReadingSourceLabel,
  formatReadingSourceProvider,
} from "./reading-sources";

describe("formatReadingSourceLabel", () => {
  it("formats distinct labels for all supported CSV, TSV, and built-in reading sources", () => {
    expect(formatReadingSourceLabel("goodreads_csv")).toBe(
      "Goodreads CSV export",
    );
    expect(formatReadingSourceLabel("storygraph_csv")).toBe(
      "StoryGraph CSV export",
    );
    expect(formatReadingSourceLabel("bookwyrm_csv")).toBe(
      "BookWyrm CSV export",
    );
    expect(formatReadingSourceLabel("calibre_csv")).toBe(
      "Calibre CSV export",
    );
    expect(formatReadingSourceLabel("openlibrary_csv")).toBe(
      "Open Library CSV export",
    );
    expect(formatReadingSourceLabel("openreads_csv")).toBe(
      "OpenReads CSV export",
    );
    expect(formatReadingSourceLabel("librarything_tsv")).toBe(
      "LibraryThing TSV export",
    );
    expect(formatReadingSourceLabel("goodreads_rss")).toBe(
      "Goodreads read shelf RSS",
    );
    expect(formatReadingSourceLabel("bookwyrm_rss")).toBe("BookWyrm RSS");
    expect(formatReadingSourceLabel("manual")).toBe("Added in Bookward");
    expect(formatReadingSourceLabel("demo")).toBe("Demo data");
  });

  it("falls back cleanly for unknown or empty sources", () => {
    expect(formatReadingSourceLabel("custom_import")).toBe("custom_import");
    expect(formatReadingSourceLabel("")).toBe("Unknown source");
  });

  it("formats manual past reads added in Bookward", () => {
    expect(formatReadingSourceLabel("manual_history")).toBe(
      "Past read added in Bookward",
    );
  });

  it("maps tracker source keys to exact provider names", () => {
    expect(formatReadingSourceProvider("goodreads_csv")).toBe("Goodreads");
    expect(formatReadingSourceProvider("goodreads_rss")).toBe("Goodreads");
    expect(formatReadingSourceProvider("storygraph_csv")).toBe(
      "The StoryGraph",
    );
    expect(formatReadingSourceProvider("bookwyrm_csv")).toBe("BookWyrm");
    expect(formatReadingSourceProvider("bookwyrm_rss")).toBe("BookWyrm");
    expect(formatReadingSourceProvider("calibre_csv")).toBe("Calibre");
    expect(formatReadingSourceProvider("openlibrary_csv")).toBe("Open Library");
    expect(formatReadingSourceProvider("openreads_csv")).toBe("OpenReads");
    expect(formatReadingSourceProvider("librarything_tsv")).toBe(
      "LibraryThing",
    );
    expect(formatReadingSourceProvider(undefined)).toBe("Goodreads");
  });
});
