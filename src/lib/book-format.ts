export const VALID_BOOK_FORMATS = ["print", "ebook", "audiobook"] as const;

export type BookFormat = (typeof VALID_BOOK_FORMATS)[number];
export type BookFormatFilter = "" | BookFormat;

export const BOOK_FORMAT_VALIDATION_MESSAGE =
  "book_format must be 'print', 'ebook', 'audiobook', or null.";

export const BOOK_FORMAT_OPTIONS: ReadonlyArray<{
  value: BookFormat;
  label: string;
}> = [
  { value: "print", label: "Print" },
  { value: "ebook", label: "Ebook" },
  { value: "audiobook", label: "Audiobook" },
];

export function normalizeBookFormat(value: unknown): BookFormat | null {
  if (typeof value !== "string") return null;
  const cleaned = value.trim().toLowerCase();
  if (
    cleaned === "print" ||
    cleaned === "ebook" ||
    cleaned === "audiobook"
  ) {
    return cleaned;
  }
  return null;
}

export function normalizeBookFormatFilter(value: unknown): BookFormatFilter {
  return normalizeBookFormat(value) ?? "";
}

export function formatBookFormatLabel(
  value: BookFormat | null | undefined,
): string {
  switch (value) {
    case "print":
      return "Print";
    case "ebook":
      return "Ebook";
    case "audiobook":
      return "Audiobook";
    default:
      return "";
  }
}

export function parseBookFormatPayload(
  value: unknown,
): { ok: true; value: BookFormat | null } | { ok: false; message: string } {
  if (value === null) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: BOOK_FORMAT_VALIDATION_MESSAGE };
  }
  const cleaned = value.trim().toLowerCase();
  if (!cleaned) {
    return { ok: true, value: null };
  }
  const normalized = normalizeBookFormat(cleaned);
  if (!normalized) {
    return { ok: false, message: BOOK_FORMAT_VALIDATION_MESSAGE };
  }
  return { ok: true, value: normalized };
}

export function parseOwnedFlagQuery(value: string | null | undefined): boolean {
  if (typeof value !== "string") return false;
  const cleaned = value.trim().toLowerCase();
  return cleaned === "1" || cleaned === "true" || cleaned === "yes" || cleaned === "on";
}
