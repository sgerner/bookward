export const EPUB_METADATA_PAYLOAD_FORMAT = "bookward_epub_metadata_v1" as const;

export interface ExtractedEpubOpfItem {
  filename: string;
  title: string;
  author: string;
  additional_authors: string[];
  isbn?: string;
  rating?: number | null;
  read_at?: string | null;
  added_at?: string | null;
  status?: string;
  tags: string[];
  original_language?: string;
  book_format?: string;
}

export interface ExtractedEpubOpfSkip {
  filename: string;
  reason: string;
}

export interface ExtractedEpubOpfBatch {
  format: typeof EPUB_METADATA_PAYLOAD_FORMAT;
  items: ExtractedEpubOpfItem[];
  skipped: ExtractedEpubOpfSkip[];
  totalFiles: number;
}

export interface ZipCentralDirEntry {
  name: string;
  flags: number;
  compressionMethod: number;
  compressedSize: number;
  uncompressedSize: number;
  localHeaderOffset: number;
}

export type XmlDocumentLike = {
  getElementsByTagName(qualifiedName: string): ArrayLike<XmlElementLike>;
};

export type XmlElementLike = {
  localName?: string;
  tagName?: string;
  textContent: string | null;
  getAttribute(name: string): string | null;
  attributes?: ArrayLike<{ name: string; value: string }>;
};

export type XmlParserFn = (xml: string) => XmlDocumentLike;

const ZIP_EOCD_SIGNATURE = 0x06054b50;
const ZIP64_EOCD_LOCATOR_SIGNATURE = 0x07064b50;
const ZIP64_EOCD_SIGNATURE = 0x06064b50;
const ZIP_CD_HEADER_SIGNATURE = 0x02014b50;
const ZIP_LOCAL_HEADER_SIGNATURE = 0x04034b50;

const MAX_ZIP_TAIL_BYTES = 65_557; // 22-byte EOCD + max 65,535-byte archive comment
const MAX_CENTRAL_DIR_BYTES = 16 * 1024 * 1024;
export const MAX_METADATA_ENTRY_BYTES = 5 * 1024 * 1024;
const MAX_OPF_FILE_BYTES = 5 * 1024 * 1024;

const NON_AUTHOR_OPF_ROLES = new Set([
  "ill",
  "edt",
  "trl",
  "nrt",
  "pbl",
  "bkp",
  "cov",
  "mrk",
  "pfr",
  "clr",
  "dsr",
  "ctb",
]);

const textDecoder = new TextDecoder("utf-8", { fatal: false });

export function isEpubFile(file: Pick<File, "name">): boolean {
  return file.name.trim().toLowerCase().endsWith(".epub");
}

export function isOpfFile(file: Pick<File, "name">): boolean {
  return file.name.trim().toLowerCase().endsWith(".opf");
}

export function isEpubOrOpfFile(file: Pick<File, "name">): boolean {
  return isEpubFile(file) || isOpfFile(file);
}

function defaultParseXml(xml: string): XmlDocumentLike {
  if (typeof DOMParser === "undefined") {
    throw new Error("DOMParser is unavailable in this environment");
  }
  const parser = new DOMParser();
  return parser.parseFromString(xml, "application/xml");
}

function readUint64AsSafeNumber(view: DataView, offset: number): number {
  const low = view.getUint32(offset, true);
  const high = view.getUint32(offset + 4, true);
  const value = high * 0x100000000 + low;
  if (!Number.isSafeInteger(value)) {
    throw new Error("ZIP64 offset exceeds safe integer range");
  }
  return value;
}

async function readBlobSliceBytes(
  blob: Blob,
  start: number,
  end: number,
): Promise<Uint8Array> {
  const safeStart = Math.max(0, Math.min(start, blob.size));
  const safeEnd = Math.max(safeStart, Math.min(end, blob.size));
  const buffer = await blob.slice(safeStart, safeEnd).arrayBuffer();
  return new Uint8Array(buffer);
}

export async function readZipCentralDirectory(
  blob: Blob,
): Promise<Map<string, ZipCentralDirEntry>> {
  if (blob.size < 22) {
    throw new Error("Not a valid ZIP/EPUB archive");
  }

  const tailSize = Math.min(blob.size, MAX_ZIP_TAIL_BYTES);
  const tailStart = blob.size - tailSize;
  const tailBytes = await readBlobSliceBytes(blob, tailStart, blob.size);
  const tailView = new DataView(
    tailBytes.buffer,
    tailBytes.byteOffset,
    tailBytes.byteLength,
  );

  let eocdOffsetInTail = -1;
  for (let i = tailBytes.byteLength - 22; i >= 0; i -= 1) {
    if (tailView.getUint32(i, true) === ZIP_EOCD_SIGNATURE) {
      const commentLength = tailView.getUint16(i + 20, true);
      if (i + 22 + commentLength === tailBytes.byteLength) {
        eocdOffsetInTail = i;
        break;
      }
    }
  }
  if (eocdOffsetInTail < 0) {
    throw new Error("Not a valid ZIP/EPUB archive (missing central directory)");
  }

  let cdSize = tailView.getUint32(eocdOffsetInTail + 12, true);
  let cdOffset = tailView.getUint32(eocdOffsetInTail + 16, true);
  let entryCount = tailView.getUint16(eocdOffsetInTail + 10, true);

  if (
    cdSize === 0xffffffff ||
    cdOffset === 0xffffffff ||
    entryCount === 0xffff
  ) {
    const locatorOffsetInTail = eocdOffsetInTail - 20;
    if (
      locatorOffsetInTail < 0 ||
      tailView.getUint32(locatorOffsetInTail, true) !==
        ZIP64_EOCD_LOCATOR_SIGNATURE
    ) {
      throw new Error("Malformed ZIP64 EPUB archive");
    }
    const zip64EocdOffset = readUint64AsSafeNumber(
      tailView,
      locatorOffsetInTail + 8,
    );
    const zip64Bytes = await readBlobSliceBytes(
      blob,
      zip64EocdOffset,
      zip64EocdOffset + 56,
    );
    if (zip64Bytes.byteLength < 56) {
      throw new Error("Malformed ZIP64 EPUB archive");
    }
    const zip64View = new DataView(
      zip64Bytes.buffer,
      zip64Bytes.byteOffset,
      zip64Bytes.byteLength,
    );
    if (zip64View.getUint32(0, true) !== ZIP64_EOCD_SIGNATURE) {
      throw new Error("Malformed ZIP64 EPUB archive");
    }
    entryCount = readUint64AsSafeNumber(zip64View, 32);
    cdSize = readUint64AsSafeNumber(zip64View, 40);
    cdOffset = readUint64AsSafeNumber(zip64View, 48);
  }

  if (cdSize > MAX_CENTRAL_DIR_BYTES) {
    throw new Error("EPUB central directory is too large");
  }
  if (cdOffset + cdSize > blob.size) {
    throw new Error("Corrupt ZIP/EPUB central directory offset");
  }

  const cdBytes = await readBlobSliceBytes(blob, cdOffset, cdOffset + cdSize);
  const cdView = new DataView(
    cdBytes.buffer,
    cdBytes.byteOffset,
    cdBytes.byteLength,
  );

  const entries = new Map<string, ZipCentralDirEntry>();
  let cursor = 0;
  let parsed = 0;
  while (cursor + 46 <= cdBytes.byteLength && parsed < entryCount) {
    if (cdView.getUint32(cursor, true) !== ZIP_CD_HEADER_SIGNATURE) {
      throw new Error("Corrupt ZIP/EPUB central directory header");
    }
    const flags = cdView.getUint16(cursor + 8, true);
    const compressionMethod = cdView.getUint16(cursor + 10, true);
    let compressedSize = cdView.getUint32(cursor + 20, true);
    let uncompressedSize = cdView.getUint32(cursor + 24, true);
    const fileNameLength = cdView.getUint16(cursor + 28, true);
    const extraFieldLength = cdView.getUint16(cursor + 30, true);
    const fileCommentLength = cdView.getUint16(cursor + 32, true);
    let localHeaderOffset = cdView.getUint32(cursor + 42, true);

    const nameStart = cursor + 46;
    const nameEnd = nameStart + fileNameLength;
    const extraEnd = nameEnd + extraFieldLength;
    const nextCursor = extraEnd + fileCommentLength;
    if (nextCursor > cdBytes.byteLength) {
      throw new Error("Truncated ZIP/EPUB central directory entry");
    }

    if (
      uncompressedSize === 0xffffffff ||
      compressedSize === 0xffffffff ||
      localHeaderOffset === 0xffffffff
    ) {
      let extraPos = nameEnd;
      while (extraPos + 4 <= extraEnd) {
        const headerId = cdView.getUint16(extraPos, true);
        const dataSize = cdView.getUint16(extraPos + 2, true);
        const dataStart = extraPos + 4;
        if (dataStart + dataSize > extraEnd) break;
        if (headerId === 0x0001) {
          let fieldPos = dataStart;
          if (uncompressedSize === 0xffffffff && fieldPos + 8 <= dataStart + dataSize) {
            uncompressedSize = readUint64AsSafeNumber(cdView, fieldPos);
            fieldPos += 8;
          }
          if (compressedSize === 0xffffffff && fieldPos + 8 <= dataStart + dataSize) {
            compressedSize = readUint64AsSafeNumber(cdView, fieldPos);
            fieldPos += 8;
          }
          if (localHeaderOffset === 0xffffffff && fieldPos + 8 <= dataStart + dataSize) {
            localHeaderOffset = readUint64AsSafeNumber(cdView, fieldPos);
          }
          break;
        }
        extraPos = dataStart + dataSize;
      }
    }

    const name = textDecoder
      .decode(cdBytes.subarray(nameStart, nameEnd))
      .replace(/^\/+/, "");
    entries.set(name, {
      name,
      flags,
      compressionMethod,
      compressedSize,
      uncompressedSize,
      localHeaderOffset,
    });
    cursor = nextCursor;
    parsed += 1;
  }

  return entries;
}

async function decompressDeflateRaw(
  compressed: Uint8Array,
  maxBytes: number,
): Promise<Uint8Array> {
  if (typeof DecompressionStream === "undefined") {
    throw new Error("Browser DecompressionStream is unavailable");
  }
  const stream = new Blob([
    compressed.buffer.slice(
      compressed.byteOffset,
      compressed.byteOffset + compressed.byteLength,
    ) as ArrayBuffer,
  ])
    .stream()
    .pipeThrough(new DecompressionStream("deflate-raw"));
  const reader = stream.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      if (!value) continue;
      total += value.byteLength;
      if (total > maxBytes) {
        throw new Error("EPUB metadata entry exceeds safe size limit");
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  const out = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    out.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return out;
}

export async function readZipEntryText(
  blob: Blob,
  entry: ZipCentralDirEntry,
): Promise<string> {
  if ((entry.flags & 0x01) !== 0) {
    throw new Error("Encrypted EPUB archive is not supported");
  }
  if (
    !Number.isSafeInteger(entry.uncompressedSize) ||
    !Number.isSafeInteger(entry.compressedSize) ||
    entry.uncompressedSize < 0 ||
    entry.compressedSize < 0
  ) {
    throw new Error("Corrupt ZIP/EPUB entry size");
  }
  if (
    entry.uncompressedSize > MAX_METADATA_ENTRY_BYTES ||
    entry.compressedSize > MAX_METADATA_ENTRY_BYTES
  ) {
    throw new Error("EPUB metadata entry exceeds safe size limit");
  }
  if (entry.localHeaderOffset + 30 > blob.size) {
    throw new Error("Corrupt ZIP/EPUB local file header");
  }
  const localHeaderBytes = await readBlobSliceBytes(
    blob,
    entry.localHeaderOffset,
    entry.localHeaderOffset + 30,
  );
  const localView = new DataView(
    localHeaderBytes.buffer,
    localHeaderBytes.byteOffset,
    localHeaderBytes.byteLength,
  );
  if (localView.getUint32(0, true) !== ZIP_LOCAL_HEADER_SIGNATURE) {
    throw new Error("Corrupt ZIP/EPUB local file header signature");
  }
  const fileNameLength = localView.getUint16(26, true);
  const extraFieldLength = localView.getUint16(28, true);
  const dataStart = entry.localHeaderOffset + 30 + fileNameLength + extraFieldLength;
  const dataEnd = dataStart + entry.compressedSize;
  if (dataEnd > blob.size) {
    throw new Error("Truncated ZIP/EPUB entry payload");
  }

  const compressedBytes = await readBlobSliceBytes(blob, dataStart, dataEnd);
  let rawBytes: Uint8Array;
  if (entry.compressionMethod === 0) {
    if (compressedBytes.byteLength > MAX_METADATA_ENTRY_BYTES) {
      throw new Error("EPUB metadata entry exceeds safe size limit");
    }
    rawBytes = compressedBytes;
  } else if (entry.compressionMethod === 8) {
    try {
      rawBytes = await decompressDeflateRaw(
        compressedBytes,
        MAX_METADATA_ENTRY_BYTES,
      );
    } catch (error) {
      if (
        error instanceof Error &&
        error.message.includes("safe size limit")
      ) {
        throw error;
      }
      throw new Error("Corrupt compressed EPUB metadata entry");
    }
  } else {
    throw new Error(
      `Unsupported ZIP compression method (${entry.compressionMethod})`,
    );
  }
  return textDecoder.decode(rawBytes);
}

function findEntryByPath(
  entries: Map<string, ZipCentralDirEntry>,
  targetPath: string,
): ZipCentralDirEntry | undefined {
  const normalized = targetPath.replace(/\\/g, "/").replace(/^\/+/, "");
  const exact = entries.get(normalized);
  if (exact) return exact;
  const lower = normalized.toLowerCase();
  for (const [key, value] of entries.entries()) {
    if (key.replace(/\\/g, "/").toLowerCase() === lower) {
      return value;
    }
  }
  return undefined;
}

function elementLocalName(el: XmlElementLike): string {
  if (el.localName) return el.localName.toLowerCase();
  const tag = (el.tagName ?? "").toLowerCase();
  const colonIdx = tag.indexOf(":");
  return colonIdx >= 0 ? tag.slice(colonIdx + 1) : tag;
}

function getElementsByLocalName(
  doc: XmlDocumentLike,
  localName: string,
): XmlElementLike[] {
  const target = localName.toLowerCase();
  const all = doc.getElementsByTagName("*");
  const matched: XmlElementLike[] = [];
  for (let i = 0; i < all.length; i += 1) {
    const el = all[i];
    if (el && elementLocalName(el) === target) {
      matched.push(el);
    }
  }
  return matched;
}

function getAttrIgnoreNamespace(
  el: XmlElementLike,
  localName: string,
): string | null {
  const direct = el.getAttribute(localName);
  if (direct !== null) return direct;
  const target = localName.toLowerCase();
  if (el.attributes) {
    for (let i = 0; i < el.attributes.length; i += 1) {
      const attr = el.attributes[i];
      if (!attr) continue;
      const name = attr.name.toLowerCase();
      const colonIdx = name.indexOf(":");
      const attrLocal = colonIdx >= 0 ? name.slice(colonIdx + 1) : name;
      if (attrLocal === target) {
        return attr.value;
      }
    }
  }
  return null;
}

function assertValidXmlDocument(doc: XmlDocumentLike): void {
  if (getElementsByLocalName(doc, "parsererror").length > 0) {
    throw new Error("Malformed XML metadata");
  }
}

export function parseContainerOpfPath(
  containerXml: string,
  parseXml: XmlParserFn = defaultParseXml,
): string {
  const doc = parseXml(containerXml);
  assertValidXmlDocument(doc);
  const rootfiles = getElementsByLocalName(doc, "rootfile");
  let fallbackPath = "";
  for (const node of rootfiles) {
    const fullPath = (node.getAttribute("full-path") ?? "").trim();
    if (!fullPath) continue;
    const mediaType = (node.getAttribute("media-type") ?? "").trim().toLowerCase();
    if (mediaType === "application/oebps-package+xml") {
      return fullPath;
    }
    if (!fallbackPath) {
      fallbackPath = fullPath;
    }
  }
  if (!fallbackPath) {
    throw new Error("Missing OPF rootfile path in META-INF/container.xml");
  }
  return fallbackPath;
}

function normalizeWhitespace(value: string): string {
  return value.replace(/\s+/g, " ").trim();
}

function extractIsbnCandidate(rawValue: string, schemeAttr: string | null): string | undefined {
  const trimmed = rawValue.trim();
  if (!trimmed) return undefined;
  const scheme = (schemeAttr ?? "").trim().toLowerCase();
  const strippedPrefix = trimmed
    .replace(/^urn:isbn:/i, "")
    .replace(/^isbn[:\s-]*/i, "")
    .trim();
  const compact = strippedPrefix.replace(/[\s-]+/g, "").toUpperCase();
  const isIsbn13 = /^(?:978|979)\d{10}$/.test(compact);
  const isIsbn10 = /^\d{9}[\dX]$/.test(compact);
  if (isIsbn13 || isIsbn10) {
    return compact;
  }
  if (scheme === "isbn") {
    const digitsOnly = strippedPrefix.replace(/[^0-9Xx]/g, "").toUpperCase();
    if (/^(?:978|979)\d{10}$/.test(digitsOnly) || /^\d{9}[\dX]$/.test(digitsOnly)) {
      return digitsOnly;
    }
  }
  return undefined;
}

function parseIsoDatePrefix(raw: unknown): string | null {
  if (typeof raw !== "string") return null;
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const match = /^(\d{4}-\d{2}-\d{2})/.exec(trimmed);
  if (!match) return null;
  if (match[1] === "0101-01-01") return null; // Calibre sentinel null date
  return match[1];
}

function parseCalibreOpfRating(raw: unknown, isTenPointScale = true): number | null {
  if (raw === null || raw === undefined || raw === "") return null;
  const num = typeof raw === "number" ? raw : Number(String(raw).trim());
  if (!Number.isFinite(num) || num <= 0) return null;
  if (isTenPointScale) {
    if (num > 10) return null;
    return Math.round((num / 2) * 100) / 100;
  }
  if (num > 5 && num <= 10) {
    return Math.round((num / 2) * 100) / 100;
  }
  if (num <= 5) {
    return Math.round(num * 100) / 100;
  }
  return null;
}

export function parseOpfMetadata(
  opfXml: string,
  filename: string,
  parseXml: XmlParserFn = defaultParseXml,
): ExtractedEpubOpfItem {
  const doc = parseXml(opfXml);
  assertValidXmlDocument(doc);

  const titleEl = getElementsByLocalName(doc, "title").find((el) =>
    normalizeWhitespace(el.textContent ?? ""),
  );
  const title = normalizeWhitespace(titleEl?.textContent ?? "").slice(0, 500);
  if (!title) {
    throw new Error("Missing book title in OPF metadata");
  }

  // EPUB 3 refines role map (e.g., <meta refines="#creator1" property="role">aut</meta>)
  const refinedRoles = new Map<string, string>();
  const metaEls = getElementsByLocalName(doc, "meta");
  for (const meta of metaEls) {
    const refines = (meta.getAttribute("refines") ?? "").trim();
    const prop = (meta.getAttribute("property") ?? "").trim().toLowerCase();
    if (refines.startsWith("#") && prop === "role") {
      const roleVal = normalizeWhitespace(meta.textContent ?? "").toLowerCase();
      if (roleVal) {
        refinedRoles.set(refines.slice(1), roleVal);
      }
    }
  }

  const creatorEls = getElementsByLocalName(doc, "creator");
  const primaryCreators: string[] = [];
  const allCreators: string[] = [];
  for (const creator of creatorEls) {
    const name = normalizeWhitespace(creator.textContent ?? "");
    if (!name) continue;
    allCreators.push(name);
    const id = (creator.getAttribute("id") ?? "").trim();
    const attrRole = (getAttrIgnoreNamespace(creator, "role") ?? "")
      .trim()
      .toLowerCase();
    const role = attrRole || (id ? refinedRoles.get(id) ?? "" : "");
    if (!role || role === "aut" || !NON_AUTHOR_OPF_ROLES.has(role)) {
      primaryCreators.push(name);
    }
  }
  const resolvedCreators =
    primaryCreators.length > 0 ? primaryCreators : allCreators;
  const dedupedCreators: string[] = [];
  const seenCreators = new Set<string>();
  for (const name of resolvedCreators) {
    const key = name.toLowerCase();
    if (seenCreators.has(key)) continue;
    seenCreators.add(key);
    dedupedCreators.push(name);
  }
  const author = dedupedCreators[0] ?? "";
  const additional_authors = dedupedCreators.slice(1);

  let isbn: string | undefined;
  for (const identifier of getElementsByLocalName(doc, "identifier")) {
    const candidate = extractIsbnCandidate(
      identifier.textContent ?? "",
      getAttrIgnoreNamespace(identifier, "scheme"),
    );
    if (candidate) {
      // Prefer ISBN-13 over ISBN-10 when both are present.
      if (!isbn || (candidate.length === 13 && isbn.length !== 13)) {
        isbn = candidate;
      }
    }
  }

  const tags: string[] = [];
  const seenTags = new Set<string>();
  for (const subject of getElementsByLocalName(doc, "subject")) {
    const raw = normalizeWhitespace(subject.textContent ?? "");
    if (!raw) continue;
    const key = raw.toLowerCase();
    if (seenTags.has(key)) continue;
    seenTags.add(key);
    tags.push(raw.slice(0, 120));
  }

  const languageEl = getElementsByLocalName(doc, "language").find((el) =>
    normalizeWhitespace(el.textContent ?? ""),
  );
  const original_language = normalizeWhitespace(languageEl?.textContent ?? "");

  let rating: number | null = null;
  let read_at: string | null = null;
  let added_at: string | null = null;
  let status = "";

  for (const meta of metaEls) {
    const nameAttr = (meta.getAttribute("name") ?? "").trim().toLowerCase();
    const propAttr = (meta.getAttribute("property") ?? "").trim().toLowerCase();
    const contentAttr = (meta.getAttribute("content") ?? "").trim();
    const textVal = normalizeWhitespace(meta.textContent ?? "");

    if (nameAttr === "calibre:rating" || propAttr === "calibre:rating") {
      const parsed = parseCalibreOpfRating(contentAttr || textVal, true);
      if (parsed !== null) {
        rating = parsed;
      }
    } else if (nameAttr === "calibre:timestamp" || propAttr === "calibre:timestamp") {
      const parsedDate = parseIsoDatePrefix(contentAttr || textVal);
      if (parsedDate) {
        added_at = parsedDate;
      }
    } else if (nameAttr.startsWith("calibre:user_metadata:#") && contentAttr) {
      const colKey = nameAttr.slice("calibre:user_metadata:".length);
      try {
        const parsedJson = JSON.parse(contentAttr) as {
          "#value#"?: unknown;
          datatype?: string;
        };
        const value = parsedJson["#value#"];
        if (value === null || value === undefined || value === "") continue;
        if (colKey === "#rating") {
          const isTenScale = parsedJson.datatype === "rating";
          const parsedRating = parseCalibreOpfRating(value, isTenScale);
          if (parsedRating !== null) rating = parsedRating;
        } else if (
          colKey === "#date_read" ||
          colKey === "#read_date" ||
          colKey === "#last_read" ||
          colKey === "#finished"
        ) {
          const parsedDate = parseIsoDatePrefix(value);
          if (parsedDate) read_at = parsedDate;
        } else if (
          colKey === "#status" ||
          colKey === "#read_status" ||
          colKey === "#shelf"
        ) {
          const strVal = normalizeWhitespace(String(value));
          if (strVal) status = strVal;
        } else if (colKey === "#read") {
          if (value === true || String(value).trim().toLowerCase() === "true") {
            if (!status) status = "read";
          } else if (
            value === false ||
            String(value).trim().toLowerCase() === "false"
          ) {
            if (!status) status = "unread";
          }
        }
      } catch {
        // Ignore malformed custom user_metadata JSON without breaking the book
      }
    }
  }

  return {
    filename,
    title,
    author,
    additional_authors,
    ...(isbn ? { isbn } : {}),
    rating,
    read_at,
    added_at,
    ...(status ? { status } : {}),
    tags,
    ...(original_language ? { original_language } : {}),
    book_format: "ebook",
  };
}

export async function extractMetadataFromEpubBlob(
  blob: Blob,
  filename: string,
  parseXml: XmlParserFn = defaultParseXml,
): Promise<ExtractedEpubOpfItem> {
  const entries = await readZipCentralDirectory(blob);
  const containerEntry = findEntryByPath(entries, "META-INF/container.xml");
  if (!containerEntry) {
    throw new Error("Missing META-INF/container.xml in EPUB archive");
  }
  const containerXml = await readZipEntryText(blob, containerEntry);
  const opfPath = parseContainerOpfPath(containerXml, parseXml);
  const opfEntry = findEntryByPath(entries, opfPath);
  if (!opfEntry) {
    throw new Error(`Missing OPF package file (${opfPath}) in EPUB archive`);
  }
  const opfXml = await readZipEntryText(blob, opfEntry);
  return parseOpfMetadata(opfXml, filename, parseXml);
}

export async function extractMetadataFromOpfBlob(
  blob: Blob,
  filename: string,
  parseXml: XmlParserFn = defaultParseXml,
): Promise<ExtractedEpubOpfItem> {
  if (blob.size === 0) {
    throw new Error("OPF file is empty");
  }
  if (blob.size > MAX_OPF_FILE_BYTES) {
    throw new Error("OPF file exceeds 5 MB limit");
  }
  const opfXml = await blob.text();
  return parseOpfMetadata(opfXml, filename, parseXml);
}

export async function extractEpubOpfBatch(
  files: Iterable<File>,
  parseXml: XmlParserFn = defaultParseXml,
): Promise<ExtractedEpubOpfBatch> {
  const items: ExtractedEpubOpfItem[] = [];
  const skipped: ExtractedEpubOpfSkip[] = [];
  let totalFiles = 0;

  for (const file of files) {
    totalFiles += 1;
    const filename = file.name || `ebook-${totalFiles}`;
    try {
      if (isEpubFile(file)) {
        items.push(await extractMetadataFromEpubBlob(file, filename, parseXml));
      } else if (isOpfFile(file)) {
        items.push(await extractMetadataFromOpfBlob(file, filename, parseXml));
      } else {
        skipped.push({
          filename,
          reason: "Unsupported file type (expected .epub or .opf)",
        });
      }
    } catch (error) {
      const reason =
        error instanceof Error && error.message.trim()
          ? error.message.trim()
          : "Could not read EPUB/OPF metadata";
      skipped.push({ filename, reason });
    }
  }

  return {
    format: EPUB_METADATA_PAYLOAD_FORMAT,
    items,
    skipped,
    totalFiles,
  };
}

export function buildEpubMetadataUploadFile(
  batch: ExtractedEpubOpfBatch,
): File {
  const payload = JSON.stringify({
    format: EPUB_METADATA_PAYLOAD_FORMAT,
    items: batch.items,
    skipped: batch.skipped,
  });
  return new File([payload], "epub-metadata.json", {
    type: "application/json",
  });
}
