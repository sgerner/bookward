import { deflateRawSync } from "node:zlib";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "./components/svelte-dom-test-harness";

function buildBrowserZipBase64(
  entries: Array<{ name: string; content: string; method?: 0 | 8; flags?: number }>,
): string {
  const encoder = new TextEncoder();
  const localParts: Uint8Array[] = [];
  const cdParts: Uint8Array[] = [];
  let offset = 0;

  for (const spec of entries) {
    const nameBytes = encoder.encode(spec.name);
    const uncompressed = encoder.encode(spec.content);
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

  const all = [...localParts, ...cdParts, eocd];
  const out = new Uint8Array(all.reduce((s, p) => s + p.length, 0));
  let pos = 0;
  for (const part of all) {
    out.set(part, pos);
    pos += part.length;
  }
  return Buffer.from(out).toString("base64");
}

describe("epub-opf-extractor in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/__virtual_epub_extractor_entry.ts",
      files: {
        "src/lib/__virtual_epub_extractor_entry.ts": `
          import {
            buildEpubMetadataUploadFile,
            extractEpubOpfBatch,
          } from "#lib/epub-opf-extractor.js";

          function base64ToBytes(b64: string): Uint8Array {
            const binary = atob(b64);
            const bytes = new Uint8Array(binary.length);
            for (let i = 0; i < binary.length; i += 1) {
              bytes[i] = binary.charCodeAt(i);
            }
            return bytes;
          }

          (window as unknown as Record<string, unknown>).__runEpubExtraction = async (
            epubBase64: string,
            opfXml: string,
          ) => {
            const epubFile = new File([base64ToBytes(epubBase64)], "dune.epub", {
              type: "application/epub+zip",
            });
            const opfFile = new File([opfXml], "piranesi.opf", {
              type: "application/oebps-package+xml",
            });
            const corruptFile = new File(["not-a-zip"], "broken.epub", {
              type: "application/epub+zip",
            });
            const batch = await extractEpubOpfBatch([epubFile, opfFile, corruptFile]);
            const uploadFile = buildEpubMetadataUploadFile(batch);
            return {
              batch,
              uploadSize: uploadFile.size,
              uploadName: uploadFile.name,
            };
          };
        `,
      },
    });
    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  });

  afterAll(async () => {
    await session?.close();
  });

  it("extracts deflate-compressed EPUB and OPF metadata using native DOMParser and DecompressionStream", async () => {
    const epubBase64 = buildBrowserZipBase64([
      {
        name: "META-INF/container.xml",
        content: `<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>`,
        method: 8,
      },
      {
        name: "OEBPS/content.opf",
        content: `<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
    <dc:title>Dune</dc:title>
    <dc:creator opf:role="aut">Frank Herbert</dc:creator>
    <dc:identifier opf:scheme="ISBN">9780441172719</dc:identifier>
    <dc:subject>Sci-Fi</dc:subject>
    <meta name="calibre:rating" content="8"/>
  </metadata>
</package>`,
        method: 8,
      },
    ]);

    const opfXml = `<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>Piranesi</dc:title>
    <dc:creator>Susanna Clarke</dc:creator>
    <dc:subject>Fantasy</dc:subject>
    <meta name="calibre:rating" content="10"/>
  </metadata>
</package>`;

    const result = await session.evaluate<{
      batch: {
        items: Array<{
          title: string;
          author: string;
          isbn?: string;
          rating?: number | null;
          tags: string[];
        }>;
        skipped: Array<{ filename: string; reason: string }>;
      };
      uploadSize: number;
      uploadName: string;
    }>(
      `window.__runEpubExtraction(${JSON.stringify(epubBase64)}, ${JSON.stringify(opfXml)})`,
    );

    expect(result.uploadName).toBe("epub-metadata.json");
    expect(result.uploadSize).toBeLessThan(4096);
    expect(result.batch.items).toHaveLength(2);
    expect(result.batch.items[0]).toMatchObject({
      title: "Dune",
      author: "Frank Herbert",
      isbn: "9780441172719",
      rating: 4,
      tags: ["Sci-Fi"],
    });
    expect(result.batch.items[1]).toMatchObject({
      title: "Piranesi",
      author: "Susanna Clarke",
      rating: 5,
      tags: ["Fantasy"],
    });
    expect(result.batch.skipped).toHaveLength(1);
    expect(result.batch.skipped[0]?.filename).toBe("broken.epub");
  });
});
