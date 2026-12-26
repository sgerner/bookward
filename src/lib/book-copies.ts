import {
  normalizeBookFormat,
  parseBookFormatPayload,
  type BookFormat,
} from "./book-format.js";
import {
  normalizeCallNumber,
  normalizeDdc,
  normalizeLcc,
  parseCallNumberPayload,
  parseDdcPayload,
  parseLccPayload,
} from "./call-numbers.js";
import {
  normalizeAcquiredAt,
  normalizeAcquisitionSource,
  normalizeCopyCondition,
  normalizeDeaccessionedAt,
  normalizeDisposalProceeds,
  normalizeDispositionStatus,
  normalizeInventoryStatus,
  normalizeLastVerifiedAt,
  normalizePurchasePrice,
  normalizeReplacementValue,
  normalizeShelfLocation,
  parseAcquiredAtPayload,
  parseAcquisitionSourcePayload,
  parseCopyConditionPayload,
  parseDeaccessionedAtPayload,
  parseDisposalProceedsPayload,
  parseDispositionStatusPayload,
  parseInventoryStatusPayload,
  parseLastVerifiedAtPayload,
  parsePurchasePricePayload,
  parseReplacementValuePayload,
  parseShelfLocationPayload,
  type CopyCondition,
  type DispositionStatus,
  type InventoryStatus,
} from "./shelf-acquisition.js";

export const MAX_COPY_ISBN_LENGTH = 32;
export const MAX_COPY_NOTE_LENGTH = 500;

export type BookCopy = {
  id: number;
  candidate_id: number | null;
  read_id: number | null;
  is_primary: boolean;
  book_format: BookFormat | null;
  isbn: string | null;
  shelf_location: string | null;
  ddc: string | null;
  lcc: string | null;
  call_number: string | null;
  acquisition_source: string | null;
  acquired_at: string | null;
  purchase_price: string | null;
  replacement_value: string | null;
  copy_condition: CopyCondition | null;
  inventory_status: InventoryStatus | null;
  last_verified_at: string | null;
  disposition_status: DispositionStatus | null;
  deaccessioned_at: string | null;
  disposal_proceeds: string | null;
  note: string;
  created_at: string;
  updated_at: string;
};

export type BookCopyInput = {
  is_primary?: boolean;
  book_format?: BookFormat | null;
  isbn?: string | null;
  shelf_location?: string | null;
  ddc?: string | null;
  lcc?: string | null;
  call_number?: string | null;
  acquisition_source?: string | null;
  acquired_at?: string | null;
  purchase_price?: string | null;
  replacement_value?: string | null;
  copy_condition?: CopyCondition | null;
  inventory_status?: InventoryStatus | null;
  last_verified_at?: string | null;
  disposition_status?: DispositionStatus | null;
  deaccessioned_at?: string | null;
  disposal_proceeds?: string | null;
  note?: string;
};

export type BookCopySyncSummary = {
  owned?: boolean;
  book_format?: BookFormat | null;
  isbn?: string | null;
  shelf_location?: string | null;
  work_ddc?: string | null;
  work_lcc?: string | null;
  ddc?: string | null;
  lcc?: string | null;
  call_number?: string | null;
  acquisition_source?: string | null;
  acquired_at?: string | null;
  purchase_price?: string | null;
  replacement_value?: string | null;
  copy_condition?: CopyCondition | null;
  inventory_status?: InventoryStatus | null;
  last_verified_at?: string | null;
  disposition_status?: DispositionStatus | null;
  deaccessioned_at?: string | null;
  disposal_proceeds?: string | null;
  status?: string;
};

export function isCopyDeaccessioned(
  copy: { disposition_status?: DispositionStatus | string | null } | null | undefined,
): boolean {
  if (!copy) return false;
  return normalizeDispositionStatus(copy.disposition_status) !== null;
}

function cleanSingleLine(value: string): string {
  return value.replace(/[\r\n]+/g, " ").replace(/\s+/g, " ").trim();
}

export function normalizeCopyIsbn(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const cleaned = cleanSingleLine(value);
  if (!cleaned) return null;
  return cleaned.length <= MAX_COPY_ISBN_LENGTH
    ? cleaned
    : cleaned.slice(0, MAX_COPY_ISBN_LENGTH);
}

export function normalizeCopyNote(value: unknown): string {
  if (typeof value !== "string") return "";
  const cleaned = value.trim();
  if (!cleaned) return "";
  return cleaned.length <= MAX_COPY_NOTE_LENGTH
    ? cleaned
    : cleaned.slice(0, MAX_COPY_NOTE_LENGTH);
}

export function parseCopyIsbnPayload(
  value: unknown,
): { ok: true; value: string | null } | { ok: false; message: string } {
  if (value === null || value === undefined) {
    return { ok: true, value: null };
  }
  if (typeof value !== "string") {
    return { ok: false, message: "isbn must be a string or null." };
  }
  const cleaned = cleanSingleLine(value);
  if (!cleaned) {
    return { ok: true, value: null };
  }
  if (cleaned.length > MAX_COPY_ISBN_LENGTH) {
    return {
      ok: false,
      message: `isbn must be ${MAX_COPY_ISBN_LENGTH} characters or fewer.`,
    };
  }
  return { ok: true, value: cleaned };
}

export function parseCopyNotePayload(
  value: unknown,
): { ok: true; value: string } | { ok: false; message: string } {
  if (value === null || value === undefined) {
    return { ok: true, value: "" };
  }
  if (typeof value !== "string") {
    return { ok: false, message: "note must be a string or null." };
  }
  const cleaned = value.trim();
  if (cleaned.length > MAX_COPY_NOTE_LENGTH) {
    return {
      ok: false,
      message: `note must be ${MAX_COPY_NOTE_LENGTH} characters or fewer.`,
    };
  }
  return { ok: true, value: cleaned };
}

export function parseBookCopyPayload(
  body: unknown,
): { ok: true; value: BookCopyInput } | { ok: false; message: string } {
  if (!body || typeof body !== "object" || Array.isArray(body)) {
    return { ok: false, message: "Send a JSON object with copy fields." };
  }
  const record = body as Record<string, unknown>;
  const output: BookCopyInput = {};

  if ("is_primary" in record && record.is_primary !== undefined) {
    if (typeof record.is_primary !== "boolean") {
      return { ok: false, message: "is_primary must be a boolean." };
    }
    output.is_primary = record.is_primary;
  }
  if ("book_format" in record && record.book_format !== undefined) {
    const parsed = parseBookFormatPayload(record.book_format);
    if (!parsed.ok) return parsed;
    output.book_format = parsed.value;
  }
  if ("isbn" in record && record.isbn !== undefined) {
    const parsed = parseCopyIsbnPayload(record.isbn);
    if (!parsed.ok) return parsed;
    output.isbn = parsed.value;
  }
  if ("shelf_location" in record && record.shelf_location !== undefined) {
    const parsed = parseShelfLocationPayload(record.shelf_location);
    if (!parsed.ok) return parsed;
    output.shelf_location = parsed.value;
  }
  if ("ddc" in record && record.ddc !== undefined) {
    const parsed = parseDdcPayload(record.ddc);
    if (!parsed.ok) return parsed;
    output.ddc = parsed.value;
  }
  if ("lcc" in record && record.lcc !== undefined) {
    const parsed = parseLccPayload(record.lcc);
    if (!parsed.ok) return parsed;
    output.lcc = parsed.value;
  }
  if ("call_number" in record && record.call_number !== undefined) {
    const parsed = parseCallNumberPayload(record.call_number);
    if (!parsed.ok) return parsed;
    output.call_number = parsed.value;
  }
  if ("acquisition_source" in record && record.acquisition_source !== undefined) {
    const parsed = parseAcquisitionSourcePayload(record.acquisition_source);
    if (!parsed.ok) return parsed;
    output.acquisition_source = parsed.value;
  }
  if ("acquired_at" in record && record.acquired_at !== undefined) {
    const parsed = parseAcquiredAtPayload(record.acquired_at);
    if (!parsed.ok) return parsed;
    output.acquired_at = parsed.value;
  }
  if ("purchase_price" in record && record.purchase_price !== undefined) {
    const parsed = parsePurchasePricePayload(record.purchase_price);
    if (!parsed.ok) return parsed;
    output.purchase_price = parsed.value;
  }
  if ("replacement_value" in record && record.replacement_value !== undefined) {
    const parsed = parseReplacementValuePayload(record.replacement_value);
    if (!parsed.ok) return parsed;
    output.replacement_value = parsed.value;
  }
  if ("copy_condition" in record && record.copy_condition !== undefined) {
    const parsed = parseCopyConditionPayload(record.copy_condition);
    if (!parsed.ok) return parsed;
    output.copy_condition = parsed.value;
  }
  if ("inventory_status" in record && record.inventory_status !== undefined) {
    const parsed = parseInventoryStatusPayload(record.inventory_status);
    if (!parsed.ok) return parsed;
    output.inventory_status = parsed.value;
  }
  if ("last_verified_at" in record && record.last_verified_at !== undefined) {
    const parsed = parseLastVerifiedAtPayload(record.last_verified_at);
    if (!parsed.ok) return parsed;
    output.last_verified_at = parsed.value;
  }
  if ("disposition_status" in record && record.disposition_status !== undefined) {
    const parsed = parseDispositionStatusPayload(record.disposition_status);
    if (!parsed.ok) return parsed;
    output.disposition_status = parsed.value;
  }
  if ("deaccessioned_at" in record && record.deaccessioned_at !== undefined) {
    const parsed = parseDeaccessionedAtPayload(record.deaccessioned_at);
    if (!parsed.ok) return parsed;
    output.deaccessioned_at = parsed.value;
  }
  if ("disposal_proceeds" in record && record.disposal_proceeds !== undefined) {
    const parsed = parseDisposalProceedsPayload(record.disposal_proceeds);
    if (!parsed.ok) return parsed;
    output.disposal_proceeds = parsed.value;
  }
  if ("note" in record && record.note !== undefined) {
    const parsed = parseCopyNotePayload(record.note);
    if (!parsed.ok) return parsed;
    output.note = parsed.value;
  }

  return { ok: true, value: output };
}

export function normalizeBookCopy(value: unknown): BookCopy | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const record = value as Record<string, unknown>;
  const id = Number(record.id);
  if (!Number.isInteger(id) || id <= 0) return null;
  const candidateId =
    record.candidate_id == null ? null : Number(record.candidate_id);
  const readId = record.read_id == null ? null : Number(record.read_id);
  return {
    id,
    candidate_id:
      candidateId !== null && Number.isInteger(candidateId) && candidateId > 0
        ? candidateId
        : null,
    read_id:
      readId !== null && Number.isInteger(readId) && readId > 0 ? readId : null,
    is_primary: Boolean(record.is_primary),
    book_format: normalizeBookFormat(record.book_format),
    isbn: normalizeCopyIsbn(record.isbn),
    shelf_location: normalizeShelfLocation(record.shelf_location),
    ddc: normalizeDdc(record.ddc),
    lcc: normalizeLcc(record.lcc),
    call_number: normalizeCallNumber(record.call_number),
    acquisition_source: normalizeAcquisitionSource(record.acquisition_source),
    acquired_at: normalizeAcquiredAt(record.acquired_at),
    purchase_price: normalizePurchasePrice(record.purchase_price),
    replacement_value: normalizeReplacementValue(record.replacement_value),
    copy_condition: normalizeCopyCondition(record.copy_condition),
    inventory_status: normalizeInventoryStatus(record.inventory_status),
    last_verified_at: normalizeLastVerifiedAt(record.last_verified_at),
    disposition_status: normalizeDispositionStatus(record.disposition_status),
    deaccessioned_at: normalizeDeaccessionedAt(record.deaccessioned_at),
    disposal_proceeds: normalizeDisposalProceeds(record.disposal_proceeds),
    note: normalizeCopyNote(record.note),
    created_at: typeof record.created_at === "string" ? record.created_at : "",
    updated_at: typeof record.updated_at === "string" ? record.updated_at : "",
  };
}

export function normalizeBookCopies(value: unknown): BookCopy[] {
  if (!Array.isArray(value)) return [];
  const normalized: BookCopy[] = [];
  for (const entry of value) {
    const copy = normalizeBookCopy(entry);
    if (copy) normalized.push(copy);
  }
  normalized.sort((a, b) => {
    const aDeaccessioned = isCopyDeaccessioned(a);
    const bDeaccessioned = isCopyDeaccessioned(b);
    if (aDeaccessioned !== bDeaccessioned) return aDeaccessioned ? 1 : -1;
    if (a.is_primary !== b.is_primary) return a.is_primary ? -1 : 1;
    return a.id - b.id;
  });
  return normalized;
}
