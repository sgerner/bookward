import { genreLabel } from "./genres.js";
import type { ClipboardWriter } from "#lib/api-token-clipboard.js";
import {
  formatBookFormatLabel,
  normalizeBookFormat,
  type BookFormat,
} from "#lib/book-format.js";
import type { CustomListItem } from "#lib/custom-lists.js";
import type { PageBook } from "#lib/server/recommendations.js";

export type ChecklistItem = {
  id: string | number;
  position?: number | null;
  title: string;
  author: string;
  seriesLabel?: string | null;
  isbn13?: string | null;
  isbn10?: string | null;
  isbn?: string | null;
  bookFormat?: BookFormat | null;
  owned?: boolean;
  note?: string | null;
};

export type ChecklistCopyStatus = {
  error: boolean;
  message: string;
};

export const CHECKLIST_COPY_FAILURE_MESSAGE =
  "Copy failed. Check clipboard permissions and try again.";

export function resolveChecklistIsbn(
  item: Pick<ChecklistItem, "isbn13" | "isbn10" | "isbn">,
): string {
  const candidates = [item.isbn13, item.isbn10, item.isbn];
  for (const raw of candidates) {
    if (typeof raw === "string") {
      const trimmed = raw.trim();
      if (trimmed) return trimmed;
    }
  }
  return "";
}

export function buildShortlistChecklistItems(
  books: readonly PageBook[],
  options: {
    excludeOwned?: boolean;
    includeNotes?: boolean;
  } = {},
): ChecklistItem[] {
  const excludeOwned = Boolean(options.excludeOwned);
  const includeNotes = Boolean(options.includeNotes);
  const items: ChecklistItem[] = [];
  for (const book of books) {
    if (excludeOwned && book.owned) continue;
    const trimmedNote = typeof book.note === "string" ? book.note.trim() : "";
    items.push({
      id: book.id,
      title: book.title,
      author: book.author,
      seriesLabel: book.series_label?.trim() || null,
      isbn13: book.isbn13?.trim() || null,
      isbn10: book.isbn10?.trim() || null,
      bookFormat: normalizeBookFormat(book.book_format),
      owned: Boolean(book.owned),
      note: includeNotes && trimmedNote ? trimmedNote : null,
    });
  }
  return items;
}

export function buildCustomListChecklistItems(
  listItems: readonly CustomListItem[],
  options: {
    includeNotes?: boolean;
  } = {},
): ChecklistItem[] {
  const includeNotes = Boolean(options.includeNotes);
  return listItems.map((item) => {
    const trimmedNote = typeof item.note === "string" ? item.note.trim() : "";
    return {
      id: item.id,
      position: item.position,
      title: item.title,
      author: item.author,
      isbn13: item.isbn13?.trim() || null,
      isbn10: item.isbn10?.trim() || null,
      isbn: item.isbn?.trim() || null,
      bookFormat: normalizeBookFormat(item.book_format),
      note: includeNotes && trimmedNote ? trimmedNote : null,
    };
  });
}

export function formatChecklistLine(
  item: ChecklistItem,
  options: { includeNotes?: boolean } = {},
): string {
  const title = item.title.trim() || "Untitled";
  const author = item.author.trim();
  const isbn = resolveChecklistIsbn(item);
  const series = item.seriesLabel?.trim() || "";
  const formatLabel = formatBookFormatLabel(item.bookFormat ?? null);

  let line = `- [ ] ${title}`;
  if (author) {
    line += ` - ${author}`;
  }
  if (isbn) {
    line += ` (${isbn})`;
  }
  const extras: string[] = [];
  if (series) extras.push(series);
  if (formatLabel) extras.push(formatLabel);
  if (extras.length > 0) {
    line += ` [${extras.join(" · ")}]`;
  }
  if (options.includeNotes && item.note?.trim()) {
    line += `\n  - Note: ${item.note.trim()}`;
  }
  return line;
}

export function formatChecklistMarkdown(options: {
  heading: string;
  filterSummary?: string;
  items: readonly ChecklistItem[];
  includeNotes?: boolean;
}): string {
  const lines: string[] = [];
  const heading = options.heading.trim();
  if (heading) {
    lines.push(`# ${heading}`);
  }
  const summary = options.filterSummary?.trim();
  if (summary) {
    lines.push(`_${summary}_`);
  }
  if (lines.length > 0 && options.items.length > 0) {
    lines.push("");
  }
  for (const item of options.items) {
    lines.push(formatChecklistLine(item, { includeNotes: options.includeNotes }));
  }
  return lines.join("\n");
}

export async function copyChecklistMarkdown(
  markdown: string,
  itemCount: number,
  clipboard: ClipboardWriter | undefined,
): Promise<ChecklistCopyStatus> {
  if (!markdown.trim() || itemCount <= 0 || !clipboard) {
    return { error: true, message: CHECKLIST_COPY_FAILURE_MESSAGE };
  }
  try {
    await clipboard.writeText(markdown);
    return {
      error: false,
      message: `Copied ${itemCount} ${itemCount === 1 ? "book" : "books"} as a Markdown checklist.`,
    };
  } catch {
    return { error: true, message: CHECKLIST_COPY_FAILURE_MESSAGE };
  }
}

export function formatShortlistSortLabel(sort: string): string {
  switch (sort) {
    case "score":
      return "Best match";
    case "release_asc":
      return "Soonest release";
    case "custom":
      return "Custom order";
    case "oldest_saved":
      return "Longest waiting";
    case "newest_saved":
      return "Recently saved";
    case "published_newest":
      return "Newest published";
    case "published_oldest":
      return "Oldest published";
    case "title":
      return "Title A–Z";
    case "author":
      return "Author A–Z";
    case "shortest":
      return "Shortest first";
    case "longest":
      return "Longest first";
    default:
      return sort;
  }
}

export function formatShortlistFilterSummary(filters: {
  sort: string;
  search?: string;
  genre?: string;
  excludedGenres?: readonly string[];
  tag?: string;
  tags?: readonly string[];
  excludedTags?: readonly string[];
  ownedOnly?: boolean;
  excludeOwned?: boolean;
  bookFormat?: BookFormat | "" | null;
  length?: string;
  seriesMode?: string;
  authorFamiliarity?: string;
  releaseStatus?: string;
  pace?: string | null;
  moods?: readonly string[];
  ageBucket?: string;
  onLoanOnly?: boolean;
  publishedAfter?: number | null;
  publishedBefore?: number | null;
  shelfLocation?: string;
  acquisitionSource?: string;
  recommendedBy?: string;
  onHoldOnly?: boolean;
  /** Set when a filter not named here narrows the list. */
  moreFilters?: boolean;
}): string {
  const parts: string[] = [`Sorted by ${formatShortlistSortLabel(filters.sort)}`];
  if (filters.search?.trim()) parts.push(`Search: "${filters.search.trim()}"`);
  if (filters.genre?.trim()) parts.push(`Genre: ${genreLabel(filters.genre.trim())}`);
  if (filters.excludedGenres && filters.excludedGenres.length > 0) {
    parts.push(`Excluding: ${filters.excludedGenres.map(genreLabel).join(", ")}`);
  }
  const includedTags =
    filters.tags && filters.tags.length > 0
      ? filters.tags.map((t) => t.trim()).filter(Boolean)
      : filters.tag?.trim()
        ? [filters.tag.trim()]
        : [];
  const excludedTags = (filters.excludedTags ?? [])
    .map((t) => t.trim())
    .filter(Boolean);
  if (includedTags.length === 1) {
    parts.push(`Tag: ${includedTags[0]}`);
  } else if (includedTags.length > 1) {
    parts.push(`Tags: ${includedTags.join(", ")}`);
  }
  if (excludedTags.length > 0) {
    parts.push(`Excluding tags: ${excludedTags.map((t) => `-${t}`).join(", ")}`);
  }
  if (filters.ownedOnly) parts.push("Owned only");
  if (filters.excludeOwned) parts.push("Excluding owned books");
  if (filters.bookFormat) {
    const label = formatBookFormatLabel(normalizeBookFormat(filters.bookFormat));
    if (label) parts.push(`Format: ${label}`);
  }
  if (filters.length?.trim()) parts.push(`Length: ${filters.length.trim()}`);
  // "all" is the unfiltered default for these three.
  for (const [label, value] of [
    ["Series", filters.seriesMode],
    ["Author", filters.authorFamiliarity],
    ["Release", filters.releaseStatus],
  ]) {
    if (value?.trim() && value.trim() !== "all") parts.push(`${label}: ${value.trim()}`);
  }
  if (filters.pace?.trim()) parts.push(`Pace: ${filters.pace.trim()}`);
  if (filters.moods && filters.moods.length > 0) {
    parts.push(`Moods: ${filters.moods.join(", ")}`);
  }
  if (filters.ageBucket?.trim()) parts.push(`Age: ${filters.ageBucket.trim()}`);
  if (filters.onLoanOnly) parts.push("On loan");
  if (filters.onHoldOnly) parts.push("On hold");
  if (filters.publishedAfter != null) parts.push(`Published from ${filters.publishedAfter}`);
  if (filters.publishedBefore != null) parts.push(`Published to ${filters.publishedBefore}`);
  // These values are private, so say only that the list is narrowed.
  if (
    filters.moreFilters ||
    filters.shelfLocation?.trim() ||
    filters.acquisitionSource?.trim() ||
    filters.recommendedBy?.trim()
  ) {
    parts.push("More filters applied");
  }
  return parts.join(" · ");
}

export function formatChecklistPrintDate(date: Date = new Date()): string {
  return date.toLocaleDateString("en-US", {
    year: "numeric",
    month: "long",
    day: "numeric",
  });
}

export type PrintController = {
  trigger: (beforePrint?: () => Promise<void> | void) => Promise<void>;
  cleanup: () => void;
};

export function createChecklistPrintController(options: {
  setActive: (active: boolean) => void;
  windowObj?: Pick<
    Window,
    "print" | "addEventListener" | "removeEventListener"
  >;
}): PrintController {
  let activeCleanup: (() => void) | null = null;

  const cleanup = () => {
    if (activeCleanup) {
      const fn = activeCleanup;
      activeCleanup = null;
      fn();
    }
    options.setActive(false);
  };

  const trigger = async (beforePrint?: () => Promise<void> | void) => {
    const win =
      options.windowObj ??
      (typeof window !== "undefined" ? window : undefined);
    if (!win || typeof win.print !== "function") return;

    cleanup();
    options.setActive(true);
    if (beforePrint) {
      await beforePrint();
    }

    // Clean up only on afterprint: where print() returns at once, a timer could
    // drop checklist mode while the preview is still open.
    const finish = () => {
      win.removeEventListener("afterprint", finish);
      if (activeCleanup === finish) {
        activeCleanup = null;
      }
      options.setActive(false);
    };

    activeCleanup = finish;
    win.addEventListener("afterprint", finish);

    try {
      win.print();
    } catch {
      finish();
    }
  };

  return { trigger, cleanup };
}
