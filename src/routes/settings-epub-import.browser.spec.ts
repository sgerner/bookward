import { deflateRawSync } from "node:zlib";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

function buildBrowserZipBase64(
  entries: Array<{ name: string; content: string; method?: 0 | 8 }>,
): string {
  const encoder = new TextEncoder();
  const localParts: Uint8Array[] = [];
  const cdParts: Uint8Array[] = [];
  let offset = 0;

  for (const spec of entries) {
    const nameBytes = encoder.encode(spec.name);
    const uncompressed = encoder.encode(spec.content);
    const method = spec.method ?? 0;
    const compressed =
      method === 8 ? new Uint8Array(deflateRawSync(uncompressed)) : uncompressed;

    const localHeader = new Uint8Array(30 + nameBytes.length);
    const lv = new DataView(localHeader.buffer);
    lv.setUint32(0, 0x04034b50, true);
    lv.setUint16(4, 20, true);
    lv.setUint16(6, 0, true);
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
    cv.setUint16(8, 0, true);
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

describe("SettingsView library import native fallback and enhanced EPUB/OPF preview/import in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_settings_epub_import_entry.svelte.ts",
      files: {
        "src/routes/__virtual_settings_epub_import_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { goto } from "$app/navigation";
          import ReaderPage from "./+page.svelte";
          import SettingsView from "../lib/components/reader/SettingsView.svelte";

          const makePageData = () => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "default",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-epub-import-1",
            initialView: "settings",
            initialSettingsView: SettingsView,
            hydrated: {
              discover: true,
              saved: true,
              decisions: true,
              history: true,
              settings: true,
            },
            backupStatus: {
              enabled: false,
              interval_hours: 24,
              retention_count: 7,
              last_success_at: null,
              last_error: null,
              next_backup_at: null,
              backups: [],
            },
            digestReview: { requested: false, ids: [], books: [] },
            books: [],
            shortlistCount: 0,
            candidateCount: 0,
            acceptedCandidateCount: 0,
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            recommendation_genres: [],
            recommendations_has_more: false,
            sources: [],
            history: [],
            readCount: 0,
            priorDecisionCount: 0,
            preparation: { active: false, scanning: false, scoring: false },
            overviewJobs: [],
            profile: {
              goodreads_url: "",
              goodreads_rss_last_sync_at: "",
              goodreads_rss_last_status: "",
              goodreads_rss_last_attempt_at: "",
              goodreads_rss_last_error: "",
              default_source_enabled: 1,
              default_source_id: 7,
              librar_url: "",
              librar_connected: 0,
              embedding_backend: "local",
              embedding_model: "local-hash-v1",
              embedding_url: "",
              embedding_api_key_set: false,
              librarr_url: "",
              librarr_api_key_set: false,
              librarr_media_type: "ebook",
              source_sync_interval_hours: 24,
              external_link_templates: [],
              muted_authors: [],
              api_tokens: [],
              saved_filter_presets: [],
              digest: {
                enabled: false,
                channels: [],
                day: 1,
                time: "08:00",
                timezone: "UTC",
                minimum_score: 70,
                maximum_books: 5,
                only_new: true,
                app_url: "",
                discord_webhook_set: false,
                email_to: "",
                email_from: "",
                smtp_host: "",
                smtp_port: 587,
                smtp_security: "starttls",
                smtp_username_set: false,
                smtp_password_set: false,
                last_period: "",
                last_delivery: null,
              },
              llm_rerank: {
                mode: "off",
                provider: "",
                model: "",
                api_url: "",
                api_key_set: false,
              },
            },
          });

          function base64ToBytes(b64: string): Uint8Array {
            const binary = atob(b64);
            const bytes = new Uint8Array(binary.length);
            for (let i = 0; i < binary.length; i += 1) {
              bytes[i] = binary.charCodeAt(i);
            }
            return bytes;
          }

          function setInputFiles(input: HTMLInputElement, files: File[]) {
            const dt = new DataTransfer();
            for (const f of files) {
              dt.items.add(f);
            }
            input.files = dt.files;
            input.dispatchEvent(new Event("change", { bubbles: true }));
          }

          let activeApp: ReturnType<typeof mount> | null = null;
          const pageProps = $state<{
            data: ReturnType<typeof makePageData>;
            form: Record<string, unknown> | null;
          }>({
            data: makePageData(),
            form: null,
          });

          const host = document.createElement("div");
          document.body.appendChild(host);

          (window as unknown as Record<string, unknown>).__mountSettings = async () => {
            if (activeApp) {
              unmount(activeApp);
            }
            pageProps.data = makePageData();
            pageProps.form = null;
            await goto("/?view=settings");
            activeApp = mount(ReaderPage, { target: host, props: pageProps });
            flushSync();
            for (let i = 0; i < 30 && !document.getElementById("epub-import-file"); i += 1) {
              await new Promise((r) => setTimeout(r, 15));
              flushSync();
            }
          };

          (window as unknown as Record<string, unknown>).__testNativeAndEnhanced = async (
            epubBase64: string,
            opfXml: string,
          ) => {
            const form = document.getElementById("csv-import-settings") as HTMLFormElement | null;
            const csvInput = document.getElementById("csv-import-file") as HTMLInputElement | null;
            const epubInput = document.getElementById("epub-import-file") as HTMLInputElement | null;
            if (!form || !csvInput || !epubInput) {
              throw new Error("Missing import form or file inputs");
            }

            // 1. Verify named tabular input excludes EPUB/OPF & multiple, and EPUB picker is unnamed
            const csvAccept = csvInput.getAttribute("accept") ?? "";
            const csvHasMultiple = csvInput.hasAttribute("multiple");
            const csvName = csvInput.getAttribute("name");
            const epubName = epubInput.getAttribute("name");

            // 2. Native submit fallback for tabular CSV
            const csvFile = new File(["Title,Author\\nDune,Frank Herbert\\n"], "library.csv", {
              type: "text/csv",
            });
            setInputFiles(csvInput, [csvFile]);
            flushSync();
            const nativeCsvEntry = new FormData(form).get("file") as File | null;
            const nativeCsvFilename = nativeCsvEntry?.name ?? "";
            const nativeCsvSize = nativeCsvEntry?.size ?? 0;

            // 3. Select EPUB + OPF in the JS-only unnamed picker and inspect native FormData(form)
            const epubFile = new File([base64ToBytes(epubBase64)], "dune.epub", {
              type: "application/epub+zip",
            });
            const opfFile = new File([opfXml], "piranesi.opf", {
              type: "application/oebps-package+xml",
            });
            setInputFiles(epubInput, [epubFile, opfFile]);
            flushSync();

            const nativeAfterEpubFiles = new FormData(form)
              .getAll("file")
              .filter((v): v is File => v instanceof File)
              .map((f) => ({ name: f.name, size: f.size }));
            const csvRequiredAfterEpub = csvInput.required;

            // 4. Intercept enhanced Preview and Import submissions
            const posted: Array<{
              action: string;
              fileName: string;
              fileType: string;
              fileSize: number;
              payloadText: string;
            }> = [];

            (window as unknown as Record<string, unknown>).__mockFormAction = async ({
              action,
              formData,
              submitter,
            }: {
              action: URL;
              formData: FormData;
              submitter: HTMLElement | null;
            }) => {
              const targetAction =
                submitter?.getAttribute("formaction") || action.search || "?/importCsv";
              const uploaded = formData.get("file") as File | null;
              const payloadText = uploaded ? await uploaded.text() : "";
              posted.push({
                action: targetAction,
                fileName: uploaded?.name ?? "",
                fileType: uploaded?.type ?? "",
                fileSize: uploaded?.size ?? 0,
                payloadText,
              });

              if (targetAction.includes("previewCsv")) {
                return {
                  result: { type: "success", status: 200, data: {} },
                  apply: () => {
                    pageProps.form = {
                      csvPreview: {
                        provider: "EPUB / OPF",
                        readyToImport: 2,
                        shelfItems: 0,
                        skipped: 0,
                        invalidRatings: 0,
                        duplicatesMerged: 0,
                        skipReasons: [],
                        invalidRatingRows: [],
                        duplicateRows: [],
                        items: [
                          { title: "Dune", author: "Frank Herbert", rating: 4, tags: ["Sci-Fi"] },
                          { title: "Piranesi", author: "Susanna Clarke", rating: 5, tags: ["Fantasy"] },
                        ],
                      },
                    };
                    flushSync();
                  },
                };
              }
              return {
                result: { type: "success", status: 200, data: {} },
                apply: () => {
                  pageProps.form = {
                    csvImport: {
                      provider: "EPUB / OPF",
                      imported: 2,
                      skipped: 0,
                      invalidRatings: 0,
                      duplicatesMerged: 0,
                      skipReasons: [],
                      invalidRatingRows: [],
                      duplicateRows: [],
                    },
                  };
                  flushSync();
                },
              };
            };

            const previewBtn = form.querySelector<HTMLButtonElement>(
              'button[formaction="?/previewCsv"]',
            );
            const importBtn = form.querySelector<HTMLButtonElement>(
              'button[type="submit"]:not([formaction])',
            );
            if (!previewBtn || !importBtn) {
              throw new Error("Missing preview or import submit buttons");
            }

            previewBtn.click();
            for (let i = 0; i < 40 && posted.length < 1; i += 1) {
              await new Promise((r) => setTimeout(r, 25));
            }
            const previewRendered = Boolean(
              form.querySelector("[data-csv-preview-panel]"),
            );

            importBtn.click();
            for (let i = 0; i < 40 && posted.length < 2; i += 1) {
              await new Promise((r) => setTimeout(r, 25));
            }
            const importRendered = Boolean(
              form.querySelector("[data-csv-import-summary]"),
            );
            const hintClearedAfterImport = !form.querySelector(
              '[data-testid="epub-browser-extract-hint"]',
            );

            return {
              csvAccept,
              csvHasMultiple,
              csvName,
              epubName,
              nativeCsvFilename,
              nativeCsvSize,
              nativeAfterEpubFiles,
              csvRequiredAfterEpub,
              epubBinarySize: epubFile.size,
              posted,
              previewRendered,
              importRendered,
              hintClearedAfterImport,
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

  it("keeps native submit restricted to tabular files and posts only extracted JSON metadata on enhanced EPUB preview/import", async () => {
    const epubBase64 = buildBrowserZipBase64([
      {
        name: "OEBPS/chapter1.xhtml",
        content: "<html><body>" + "A".repeat(120_000) + "</body></html>",
        method: 0,
      },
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

    await session.evaluate("window.__mountSettings()");
    const result = await session.evaluate<{
      csvAccept: string;
      csvHasMultiple: boolean;
      csvName: string | null;
      epubName: string | null;
      nativeCsvFilename: string;
      nativeCsvSize: number;
      nativeAfterEpubFiles: Array<{ name: string; size: number }>;
      csvRequiredAfterEpub: boolean;
      epubBinarySize: number;
      posted: Array<{
        action: string;
        fileName: string;
        fileType: string;
        fileSize: number;
        payloadText: string;
      }>;
      previewRendered: boolean;
      importRendered: boolean;
      hintClearedAfterImport: boolean;
    }>(
      `window.__testNativeAndEnhanced(${JSON.stringify(epubBase64)}, ${JSON.stringify(opfXml)})`,
    );

    // Named tabular input keeps server upload fallback and excludes EPUBs
    expect(result.csvName).toBe("file");
    expect(result.csvHasMultiple).toBe(false);
    expect(result.csvAccept).not.toContain(".epub");
    expect(result.csvAccept).not.toContain(".opf");
    expect(result.nativeCsvFilename).toBe("library.csv");
    expect(result.nativeCsvSize).toBeGreaterThan(0);

    // JS-only EPUB picker is unnamed so native submit never includes raw EPUBs
    expect(result.epubName).toBeNull();
    expect(result.csvRequiredAfterEpub).toBe(false);
    expect(result.epubBinarySize).toBeGreaterThan(100_000);
    for (const file of result.nativeAfterEpubFiles) {
      expect(file.name).toBe("");
      expect(file.size).toBe(0);
    }

    // Enhanced preview and import both post compact JSON metadata only
    expect(result.posted).toHaveLength(2);
    expect(result.posted[0]?.action).toContain("previewCsv");
    expect(result.posted[0]?.fileName).toBe("epub-metadata.json");
    expect(result.posted[0]?.fileSize).toBeLessThan(4096);
    const previewPayload = JSON.parse(result.posted[0]!.payloadText) as {
      format: string;
      items: Array<{ title: string; author: string }>;
    };
    expect(previewPayload.format).toBe("bookward_epub_metadata_v1");
    expect(previewPayload.items.map((item) => item.title)).toEqual([
      "Dune",
      "Piranesi",
    ]);
    expect(result.previewRendered).toBe(true);

    expect(result.posted[1]?.action).toContain("importCsv");
    expect(result.posted[1]?.fileName).toBe("epub-metadata.json");
    expect(result.posted[1]?.fileSize).toBeLessThan(4096);
    expect(result.importRendered).toBe(true);
    expect(result.hintClearedAfterImport).toBe(true);
  });
});
