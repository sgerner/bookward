const READING_SOURCE_LABELS: Record<string, string> = {
  bookward_json: "Bookward JSON export",
  goodreads_csv: "Goodreads CSV export",
  storygraph_csv: "StoryGraph CSV export",
  bookwyrm_csv: "BookWyrm CSV export",
  calibre_csv: "Calibre CSV export",
  calibre_db: "Calibre database",
  openlibrary_csv: "Open Library CSV export",
  openreads_csv: "OpenReads CSV export",
  librarything_tsv: "LibraryThing TSV export",
  hardcover_csv: "Hardcover CSV export",
  fable_csv: "Fable CSV export",
  custom_csv: "Custom CSV export",
  epub_metadata: "EPUB / OPF metadata",
  libby_timeline: "Libby Timeline export",
  bibtex: "BibTeX bibliography",
  ris: "RIS bibliography",
  goodreads_rss: "Goodreads read shelf RSS",
  manual: "Added in Bookward",
  manual_history: "Past read added in Bookward",
  demo: "Demo data",
};

const READING_SOURCE_PROVIDERS: Record<string, string> = {
  bookward_json: "Bookward JSON",
  goodreads_csv: "Goodreads",
  goodreads_rss: "Goodreads",
  storygraph_csv: "The StoryGraph",
  bookwyrm_csv: "BookWyrm",
  calibre_csv: "Calibre",
  calibre_db: "Calibre",
  openlibrary_csv: "Open Library",
  openreads_csv: "OpenReads",
  librarything_tsv: "LibraryThing",
  hardcover_csv: "Hardcover",
  fable_csv: "Fable",
  custom_csv: "Custom CSV",
  epub_metadata: "EPUB / OPF",
  libby_timeline: "Libby",
  bibtex: "BibTeX",
  ris: "RIS",
};

export function formatReadingSourceLabel(source: string): string {
  return READING_SOURCE_LABELS[source] ?? (source || "Unknown source");
}

export function formatReadingSourceProvider(source?: string): string {
  if (!source) return "Goodreads";
  return READING_SOURCE_PROVIDERS[source] ?? source;
}

export type BookwardJsonCollectionCounts = {
  shortlist: number;
  decisions: number;
  challenges: number;
  lists: number;
  book_relationships: number;
  book_components: number;
  custom_field_definitions: number;
  quotes: number;
  completions: number;
  awards: number;
  companion_links: number;
};

const COLLECTION_NOUNS: Array<[keyof BookwardJsonCollectionCounts, string]> = [
  ["shortlist", "shortlist book"],
  ["decisions", "decision"],
  ["lists", "list"],
  ["challenges", "challenge"],
  ["book_relationships", "relationship"],
  ["book_components", "component"],
  ["custom_field_definitions", "custom field"],
  ["quotes", "quote"],
  ["completions", "completion"],
  ["awards", "award"],
  ["companion_links", "companion link"],
];

export function formatCollectionCountParts(
  collections?: BookwardJsonCollectionCounts,
): string[] {
  if (!collections) return [];
  return COLLECTION_NOUNS.filter(([key]) => collections[key] > 0).map(
    ([key, noun]) =>
      `${collections[key]} ${noun}${collections[key] === 1 ? "" : "s"}`,
  );
}
