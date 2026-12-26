import { deflateRawSync } from "node:zlib";
import { describe, expect, it } from "vitest";
import {
  EPUB_METADATA_PAYLOAD_FORMAT,
  MAX_METADATA_ENTRY_BYTES,
  buildEpubMetadataUploadFile,
  extractEpubOpfBatch,
  extractMetadataFromEpubBlob,
  isEpubOrOpfFile,
  parseContainerOpfPath,
  parseOpfMetadata,
  readZipCentralDirectory,
  readZipEntryText,
  type XmlDocumentLike,
  type XmlElementLike,
} from "./epub-opf-extractor.js";

/**
 * Minimal zero-dependency XML DOM adapter for Node-based Vitest tests
 * (in browsers, epub-opf-extractor uses native DOMParser).
 */
function parseTestXml(xml: string): XmlDocumentLike {
  const elements: XmlElementLike[] = [];
  const trimmed = xml.trim();
  if (!trimmed.startsWith("<") || trimmed.includes("<broken")) {
    elements.push({
      localName: "parsererror",
      tagName: "parsererror",
      textContent: "Malformed XML",
      getAttribute: () => null,
      attributes: [],
    });
    return {
      getElementsByTagName: () => elements,
    };
  }

  const entityMap: Record<string, string> = {
    "&quot;": '"',
    "&apos;": "'",
    "&lt;": "<",
    "&gt;": ">",
    "&amp;": "&",
  };
  const decodeEntities = (raw: string): string =>
    raw.replace(
      /&(quot|apos|lt|gt|amp);/g,
      (entity) => entityMap[entity] ?? entity,
    );

  const extractPlainText = (raw: string): string => {
    let out = "";
    let inTag = false;
    for (let i = 0; i < raw.length; i += 1) {
      const ch = raw[i];
      if (ch === "<") {
        inTag = true;
      } else if (ch === ">") {
        inTag = false;
      } else if (!inTag) {
        out += ch;
      }
    }
    return out;
  };

  const tagRe =
    /<([A-Za-z_][\w:.-]*)((?:\s+[^\s=/>]+="[^"]*"|\s+[^\s=/>]+='[^']*')*)\s*(\/)?>/g;
  let match: RegExpExecArray | null;
  while ((match = tagRe.exec(xml)) !== null) {
    const tagName = match[1] ?? "";
    const attrsRaw = match[2] ?? "";
    const selfClosing = Boolean(match[3]);
    const attrs: Array<{ name: string; value: string }> = [];
    const attrMap = new Map<string, string>();
    const attrRe = /([^\s=/>]+)=(?:"([^"]*)"|'([^']*)')/g;
    let attrMatch: RegExpExecArray | null;
    while ((attrMatch = attrRe.exec(attrsRaw)) !== null) {
      const name = attrMatch[1] ?? "";
      const val = decodeEntities(attrMatch[2] ?? attrMatch[3] ?? "");
      attrs.push({ name, value: val });
      attrMap.set(name, val);
    }

    let textContent = "";
    if (!selfClosing) {
      const closeTag = `</${tagName}>`;
      const closeIdx = xml.indexOf(closeTag, tagRe.lastIndex);
      if (closeIdx >= 0) {
        const inner = xml.slice(tagRe.lastIndex, closeIdx);
        textContent = decodeEntities(extractPlainText(inner));
      }
    }

    const colonIdx = tagName.indexOf(":");
    const localName = colonIdx >= 0 ? tagName.slice(colonIdx + 1) : tagName;
    elements.push({
      localName,
      tagName,
      textContent,
      getAttribute: (name: string) => attrMap.get(name) ?? null,
      attributes: attrs,
    });
  }

  return {
    getElementsByTagName: (qualifiedName: string) =>
      qualifiedName === "*"
        ? elements
        : elements.filter((el) => el.tagName === qualifiedName),
  };
}

interface TestZipEntrySpec {
  name: string;
  content: Uint8Array | string;
  method?: 0 | 8;
  flags?: number;
}

function buildZipBytes(entries: TestZipEntrySpec[]): Uint8Array {
  const encoder = new TextEncoder();
  const localParts: Uint8Array[] = [];
  const cdParts: Uint8Array[] = [];
  let offset = 0;

  for (const spec of entries) {
    const nameBytes = encoder.encode(spec.name);
    const uncompressed =
      typeof spec.content === "string"
        ? encoder.encode(spec.content)
        : spec.content;
    const method = spec.method ?? 0;
    const flags = spec.flags ?? 0;
    const compressed =
      method === 8 ? new Uint8Array(deflateRawSync(uncompressed)) : uncompressed;

    const localHeader = new Uint8Array(30 + nameBytes.length);
    const lv = new DataView(localHeader.buffer);
    lv.setUint32(0, 0x04034b50, true);
    lv.setUint16(4, 20, true);
    lv.setUint16(6, flags, true);
    lv.setUint16(8, method, true);
    lv.setUint32(18, compressed.length, true);
    lv.setUint32(22, uncompressed.length, true);
    lv.setUint16(26, nameBytes.length, true);
    lv.setUint16(28, 0, true);
    localHeader.set(nameBytes, 30);

    localParts.push(localHeader, compressed);

    const cdHeader = new Uint8Array(46 + nameBytes.length);
    const cv = new DataView(cdHeader.buffer);
    cv.setUint32(0, 0x02014b50, true);
    cv.setUint16(4, 20, true);
    cv.setUint16(6, 20, true);
    cv.setUint16(8, flags, true);
    cv.setUint16(10, method, true);
    cv.setUint32(20, compressed.length, true);
    cv.setUint32(24, uncompressed.length, true);
    cv.setUint16(28, nameBytes.length, true);
    cv.setUint16(30, 0, true);
    cv.setUint16(32, 0, true);
    cv.setUint32(42, offset, true);
    cdHeader.set(nameBytes, 46);
    cdParts.push(cdHeader);

    offset += localHeader.length + compressed.length;
  }

  const cdOffset = offset;
  const cdSize = cdParts.reduce((sum, part) => sum + part.length, 0);
  const eocd = new Uint8Array(22);
  const ev = new DataView(eocd.buffer);
  ev.setUint32(0, 0x06054b50, true);
  ev.setUint16(8, entries.length, true);
  ev.setUint16(10, entries.length, true);
  ev.setUint32(12, cdSize, true);
  ev.setUint32(16, cdOffset, true);
  ev.setUint16(20, 0, true);

  const allParts = [...localParts, ...cdParts, eocd];
  const totalSize = allParts.reduce((sum, part) => sum + part.length, 0);
  const out = new Uint8Array(totalSize);
  let cursor = 0;
  for (const part of allParts) {
    out.set(part, cursor);
    cursor += part.length;
  }
  return out;
}

const SAMPLE_CONTAINER_XML = `<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>`;

const SAMPLE_OPF_XML = `<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uuid_id">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>Dune</dc:title>
    <dc:creator opf:role="aut">Frank Herbert</dc:creator>
    <dc:creator opf:role="ill">John Schoenherr</dc:creator>
    <dc:identifier opf:scheme="ISBN">978-0-441-17271-9</dc:identifier>
    <dc:subject>Science Fiction</dc:subject>
    <dc:subject>Classic</dc:subject>
    <dc:language>en</dc:language>
    <meta name="calibre:rating" content="9.0"/>
    <meta name="calibre:timestamp" content="2024-03-01T12:00:00+00:00"/>
    <meta name="calibre:user_metadata:#date_read" content="{&quot;#value#&quot;:&quot;2024-03-15T00:00:00+00:00&quot;,&quot;datatype&quot;:&quot;datetime&quot;}"/>
  </metadata>
</package>`;

describe("epub-opf-extractor", () => {
  it("identifies .epub and .opf files case-insensitively", () => {
    expect(isEpubOrOpfFile({ name: "book.epub" })).toBe(true);
    expect(isEpubOrOpfFile({ name: "metadata.OPF" })).toBe(true);
    expect(isEpubOrOpfFile({ name: "metadata.db" })).toBe(false);
    expect(isEpubOrOpfFile({ name: "library.csv" })).toBe(false);
  });

  it("extracts deflate-compressed EPUB metadata via File.slice without reading chapter payloads", async () => {
    const hugeChapter = new Uint8Array(2 * 1024 * 1024); // 2 MB dummy chapter
    hugeChapter.fill(65);
    const epubBytes = buildZipBytes([
      { name: "mimetype", content: "application/epub+zip", method: 0 },
      { name: "META-INF/container.xml", content: SAMPLE_CONTAINER_XML, method: 8 },
      { name: "OEBPS/chapter1.xhtml", content: hugeChapter, method: 0 },
      { name: "OEBPS/content.opf", content: SAMPLE_OPF_XML, method: 8 },
    ]);

    const realBlob = new Blob([epubBytes as BlobPart], {
      type: "application/epub+zip",
    });
    let totalBytesSliced = 0;
    const trackedBlob = new Proxy(realBlob, {
      get(target, prop, receiver) {
        if (prop === "slice") {
          return (start?: number, end?: number, contentType?: string) => {
            const s = Math.max(0, start ?? 0);
            const e = Math.min(target.size, end ?? target.size);
            totalBytesSliced += Math.max(0, e - s);
            return target.slice(start, end, contentType);
          };
        }
        const value = Reflect.get(target, prop, target);
        return typeof value === "function" ? value.bind(target) : value;
      },
    });

    const item = await extractMetadataFromEpubBlob(
      trackedBlob,
      "dune.epub",
      parseTestXml,
    );

    expect(item.title).toBe("Dune");
    expect(item.author).toBe("Frank Herbert");
    expect(item.additional_authors).toEqual([]);
    expect(item.isbn).toBe("9780441172719");
    expect(item.rating).toBe(4.5);
    expect(item.read_at).toBe("2024-03-15");
    expect(item.added_at).toBe("2024-03-01");
    expect(item.tags).toEqual(["Science Fiction", "Classic"]);
    expect(item.original_language).toBe("en");
    // Only EOCD tail, central directory, container.xml, and content.opf were read —
    // well below the 2 MB chapter size.
    expect(totalBytesSliced).toBeLessThan(80_000);
  });

  it("extracts mixed batches of valid EPUB/OPF and reports per-file skip reasons for corrupt or encrypted files", async () => {
    const validEpub = buildZipBytes([
      { name: "META-INF/container.xml", content: SAMPLE_CONTAINER_XML, method: 0 },
      { name: "OEBPS/content.opf", content: SAMPLE_OPF_XML, method: 8 },
    ]);
    const encryptedEpub = buildZipBytes([
      {
        name: "META-INF/container.xml",
        content: SAMPLE_CONTAINER_XML,
        method: 0,
        flags: 0x01,
      },
    ]);
    const validOpf = `<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>Piranesi</dc:title>
    <dc:creator>Susanna Clarke</dc:creator>
    <dc:identifier>urn:isbn:9781635575637</dc:identifier>
    <dc:subject>Fantasy</dc:subject>
    <meta name="calibre:rating" content="10"/>
  </metadata>
</package>`;

    const files = [
      new File([validEpub as BlobPart], "dune.epub", {
        type: "application/epub+zip",
      }),
      new File([validOpf], "piranesi.opf", {
        type: "application/oebps-package+xml",
      }),
      new File([encryptedEpub as BlobPart], "locked.epub", {
        type: "application/epub+zip",
      }),
      new File(["not a zip archive at all"], "corrupt.epub", {
        type: "application/epub+zip",
      }),
      new File(["<broken xml"], "malformed.opf", {
        type: "application/oebps-package+xml",
      }),
    ];

    const batch = await extractEpubOpfBatch(files, parseTestXml);
    expect(batch.format).toBe(EPUB_METADATA_PAYLOAD_FORMAT);
    expect(batch.totalFiles).toBe(5);
    expect(batch.items.map((item) => item.title)).toEqual(["Dune", "Piranesi"]);
    expect(batch.items[1]?.rating).toBe(5);
    expect(batch.items[1]?.isbn).toBe("9781635575637");

    expect(batch.skipped).toHaveLength(3);
    const skipByFile = new Map(
      batch.skipped.map((entry) => [entry.filename, entry.reason]),
    );
    expect(skipByFile.get("locked.epub")).toContain("Encrypted");
    expect(skipByFile.get("corrupt.epub")).toContain("Not a valid ZIP/EPUB");
    expect(skipByFile.get("malformed.opf")).toContain("Malformed XML");

    const uploadFile = buildEpubMetadataUploadFile(batch);
    expect(uploadFile.name).toBe("epub-metadata.json");
    expect(uploadFile.size).toBeLessThan(10_000);
    const parsedUpload = JSON.parse(await uploadFile.text()) as {
      format: string;
      items: unknown[];
      skipped: unknown[];
    };
    expect(parsedUpload.format).toBe(EPUB_METADATA_PAYLOAD_FORMAT);
    expect(parsedUpload.items).toHaveLength(2);
    expect(parsedUpload.skipped).toHaveLength(3);
  });

  it("parses container.xml and standalone OPF helpers directly", async () => {
    expect(parseContainerOpfPath(SAMPLE_CONTAINER_XML, parseTestXml)).toBe(
      "OEBPS/content.opf",
    );
    const opf = parseOpfMetadata(SAMPLE_OPF_XML, "sample.opf", parseTestXml);
    expect(opf.title).toBe("Dune");

    const zipBytes = buildZipBytes([
      { name: "hello.txt", content: "world", method: 8 },
    ]);
    const blob = new Blob([zipBytes as BlobPart]);
    const entries = await readZipCentralDirectory(blob);
    const hello = entries.get("hello.txt");
    expect(hello).toBeDefined();
    expect(await readZipEntryText(blob, hello!)).toBe("world");
  });

  it("bounds compressedSize before reading entry payload into an ArrayBuffer for stored and deflated entries", async () => {
    const oversizedCompressed = MAX_METADATA_ENTRY_BYTES + 1;
    let sliceCalls = 0;
    const fakeBlob = {
      size: oversizedCompressed + 1024,
      slice() {
        sliceCalls += 1;
        throw new Error(
          "blob.slice should not be called for oversized compressedSize",
        );
      },
    } as unknown as Blob;

    for (const compressionMethod of [0, 8]) {
      await expect(
        readZipEntryText(fakeBlob, {
          name: "OEBPS/content.opf",
          flags: 0,
          compressionMethod,
          compressedSize: oversizedCompressed,
          uncompressedSize: 128,
          localHeaderOffset: 0,
        }),
      ).rejects.toThrow("EPUB metadata entry exceeds safe size limit");
    }
    expect(sliceCalls).toBe(0);

    await expect(
      readZipEntryText(fakeBlob, {
        name: "OEBPS/content.opf",
        flags: 0,
        compressionMethod: 8,
        compressedSize: -1,
        uncompressedSize: 128,
        localHeaderOffset: 0,
      }),
    ).rejects.toThrow("Corrupt ZIP/EPUB entry size");
    expect(sliceCalls).toBe(0);
  });

  it("preserves comma-containing OPF creator names intact alongside a second creator", () => {
    const opfXml = `<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>The Norton Book of Science Fiction</dc:title>
    <dc:creator opf:role="aut">Le Guin, Ursula K.</dc:creator>
    <dc:creator opf:role="aut">Brian Attebery</dc:creator>
  </metadata>
</package>`;
    const parsed = parseOpfMetadata(opfXml, "norton-sf.opf", parseTestXml);
    expect(parsed.author).toBe("Le Guin, Ursula K.");
    expect(parsed.additional_authors).toEqual(["Brian Attebery"]);
  });
});
