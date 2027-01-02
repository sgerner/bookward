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
    expect(formatReadingSourceLabel("calibre_db")).toBe("Calibre database");
    expect(formatReadingSourceLabel("openlibrary_csv")).toBe(
      "Open Library CSV export",
    );
    expect(formatReadingSourceLabel("openreads_csv")).toBe(
      "OpenReads CSV export",
    );
    expect(formatReadingSourceLabel("librarything_tsv")).toBe(
      "LibraryThing TSV export",
    );
    expect(formatReadingSourceLabel("hardcover_csv")).toBe(
      "Hardcover CSV export",
    );
    expect(formatReadingSourceLabel("fable_csv")).toBe("Fable CSV export");
    expect(formatReadingSourceLabel("custom_csv")).toBe("Custom CSV export");
    expect(formatReadingSourceLabel("epub_metadata")).toBe(
      "EPUB / OPF metadata",
    );
    expect(formatReadingSourceLabel("libby_timeline")).toBe(
      "Libby Timeline export",
    );
    expect(formatReadingSourceLabel("bookward_json")).toBe(
      "Bookward JSON export",
    );
    expect(formatReadingSourceLabel("bibtex")).toBe("BibTeX bibliography");
    expect(formatReadingSourceLabel("ris")).toBe("RIS bibliography");
    expect(formatReadingSourceLabel("goodreads_rss")).toBe(
      "Goodreads read shelf RSS",
    );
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
    expect(formatReadingSourceProvider("calibre_csv")).toBe("Calibre");
    expect(formatReadingSourceProvider("calibre_db")).toBe("Calibre");
    expect(formatReadingSourceProvider("openlibrary_csv")).toBe("Open Library");
    expect(formatReadingSourceProvider("openreads_csv")).toBe("OpenReads");
    expect(formatReadingSourceProvider("librarything_tsv")).toBe(
      "LibraryThing",
    );
    expect(formatReadingSourceProvider("hardcover_csv")).toBe("Hardcover");
    expect(formatReadingSourceProvider("fable_csv")).toBe("Fable");
    expect(formatReadingSourceProvider("custom_csv")).toBe("Custom CSV");
    expect(formatReadingSourceProvider("epub_metadata")).toBe("EPUB / OPF");
    expect(formatReadingSourceProvider("libby_timeline")).toBe("Libby");
    expect(formatReadingSourceProvider("bookward_json")).toBe("Bookward JSON");
    expect(formatReadingSourceProvider("bibtex")).toBe("BibTeX");
    expect(formatReadingSourceProvider("ris")).toBe("RIS");
    expect(formatReadingSourceProvider(undefined)).toBe("Goodreads");
  });
});
