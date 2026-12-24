import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("CopyCitationControl, ExportReferencesControl, and Personal Lists citation flows in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_citations_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_CitationsHost.svelte": `
          <script lang="ts">
            import CopyCitationControl from "./CopyCitationControl.svelte";
            import ExportReferencesControl from "./ExportReferencesControl.svelte";
            import CustomListsPanel from "./CustomListsPanel.svelte";
            import StatusRegion from "../StatusRegion.svelte";
            import type { CitationBookInput } from "#lib/citations.js";
            import type { CustomListSummary } from "#lib/custom-lists.js";

            const sampleBooks: CitationBookInput[] = [
              {
                title: "Seeing Like a State",
                author: "James C. Scott",
                isbn13: "9780300078152",
                release_date: "1998-03-01",
                note: "Seminar primary source",
              },
              {
                title: "The Dawn of Everything",
                author: "David Graeber and David Wengrow",
                isbn13: "9780374157357",
                published_on: "2021-11-09",
              },
            ];

            const lists: CustomListSummary[] = [
              {
                id: 7,
                name: "Nonfiction Research 2026",
                description: "Primary sources and essays for fall seminar",
                item_count: 2,
                members: [],
                created_at: "2026-01-01T00:00:00Z",
                updated_at: "2026-01-01T00:00:00Z",
              },
            ];

            let selectedListId = $state<number | null>(7);
            let announcement = $state("");
            let announcementSeq = $state(0);

            function announce(message: string) {
              announcement = message;
              announcementSeq += 1;
            }
          </script>

          <main class="p-6 space-y-8">
            <section data-standalone-controls>
              <div class="flex items-center gap-3">
                <CopyCitationControl
                  book={sampleBooks[0]}
                  controlId="card-1"
                  onSuccess={announce}
                  onError={announce}
                />
                <ExportReferencesControl
                  books={sampleBooks}
                  exportName="Filtered Reading History"
                  controlId="history-partial"
                  loadedCount={2}
                  totalCount={25}
                  partial={true}
                  scopeNoun="view"
                  includeCopyBibliography={true}
                  onSuccess={announce}
                  onError={announce}
                />
              </div>
              <StatusRegion
                message={announcement}
                contextKey={\`citation-status-\${announcementSeq}\`}
                immediate
                announceOnMount
              />
            </section>

            <section data-personal-lists-host>
              <CustomListsPanel
                {lists}
                {selectedListId}
                profileHeaders={{}}
                onSelectList={(id) => (selectedListId = id)}
                onListsChanged={() => undefined}
              />
            </section>
          </main>
        `,
        "src/lib/components/reader/__virtual_citations_entry.ts": `
          import "../../../routes/layout.css";
          import { mount } from "svelte";
          import Host from "./__virtual_CitationsHost.svelte";

          const copiedTexts: string[] = [];
          const downloads: Array<{ filename: string; content: string; type: string }> = [];

          Object.defineProperty(navigator, "clipboard", {
            configurable: true,
            value: {
              writeText: async (text: string) => {
                copiedTexts.push(text);
              },
            },
          });

          const blobMap = new Map<string, Blob>();
          let blobSeq = 0;
          URL.createObjectURL = (blob: Blob) => {
            const url = \`blob:test-\${++blobSeq}\`;
            blobMap.set(url, blob);
            return url;
          };
          URL.revokeObjectURL = () => undefined;

          const origClick = HTMLAnchorElement.prototype.click;
          HTMLAnchorElement.prototype.click = function () {
            if (this.download && this.href.startsWith("blob:test-")) {
              const blob = blobMap.get(this.href);
              if (blob) {
                void blob.text().then((content) => {
                  downloads.push({
                    filename: this.download,
                    content,
                    type: blob.type,
                  });
                });
              }
              return;
            }
            return origClick.call(this);
          };

          const origFetch = window.fetch.bind(window);
          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input.toString();
            if (url.endsWith("/api/lists/7")) {
              return new Response(
                JSON.stringify({
                  id: 7,
                  name: "Nonfiction Research 2026",
                  description: "Primary sources and essays for fall seminar",
                  item_count: 2,
                  created_at: "2026-01-01T00:00:00Z",
                  updated_at: "2026-01-01T00:00:00Z",
                  items: [
                    {
                      id: 101,
                      list_id: 7,
                      book_type: "read",
                      candidate_id: null,
                      read_id: 11,
                      position: 1,
                      note: "Key state-building argument",
                      title: "Seeing Like a State",
                      author: "James C. Scott",
                      status: "read",
                      rating: 5,
                      read_at: "2026-02-01",
                      cover_url: "",
                      isbn13: "9780300078152",
                      created_at: "2026-01-01T00:00:00Z",
                      updated_at: "2026-01-01T00:00:00Z",
                    },
                    {
                      id: 102,
                      list_id: 7,
                      book_type: "candidate",
                      candidate_id: 22,
                      read_id: null,
                      position: 2,
                      note: "",
                      title: "The Dawn of Everything",
                      author: "David Graeber and David Wengrow",
                      status: "saved",
                      rating: null,
                      read_at: null,
                      cover_url: "",
                      isbn13: "9780374157357",
                      created_at: "2026-01-02T00:00:00Z",
                      updated_at: "2026-01-02T00:00:00Z",
                    },
                  ],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            return origFetch(input, init);
          };

          (window as unknown as Record<string, unknown>).__citationsHarness = {
            getCopied: () => [...copiedTexts],
            clearCopied: () => {
              copiedTexts.length = 0;
            },
            getDownloads: () => [...downloads],
            clearDownloads: () => {
              downloads.length = 0;
            },
          };

          const target = document.createElement("div");
          document.body.appendChild(target);
          mount(Host, { target });
        `,
      },
    });

    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  async function waitForExpr(expr: string, timeoutMs = 4000) {
    const start = Date.now();
    while (Date.now() - start < timeoutMs) {
      const ok = await session.evaluate<boolean>(`Boolean(${expr})`);
      if (ok) return;
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
    throw new Error(`Timed out waiting for: ${expr}`);
  }

  it("opens CopyCitationControl popover, copies APA and BibTeX, restores focus, and announces via StatusRegion", async () => {
    await waitForExpr(`document.querySelector('[data-custom-list-item="101"]')`);

    const result = await session.evaluate<{
      isOpen: boolean;
      restoredFocus: boolean;
      statusText: string;
      copied: string[];
    }>(`(async () => {
      const h = window.__citationsHarness;
      h.clearCopied();
      const trigger = document.querySelector('[data-standalone-controls] button[data-card-action="cite"]');
      if (!trigger) throw new Error("Missing Cite trigger");
      trigger.click();
      await new Promise((r) => setTimeout(r, 30));

      const panelId = trigger.getAttribute("aria-controls") || "";
      const panel = document.getElementById(panelId);
      const isOpen = panel !== null && !panel.hidden;

      const apaBtn = panel && panel.querySelector('[data-copy-citation-format="apa"]');
      if (!apaBtn) throw new Error("Missing APA button");
      apaBtn.click();
      await new Promise((r) => setTimeout(r, 50));

      const restoredFocus = document.activeElement === trigger;
      const statusEl = document.querySelector('[data-standalone-controls] [role="status"]');
      const statusText = statusEl ? statusEl.textContent || "" : "";

      trigger.click();
      await new Promise((r) => setTimeout(r, 30));
      const bibBtn = panel && panel.querySelector('[data-copy-citation-format="bibtex"]');
      if (!bibBtn) throw new Error("Missing BibTeX button");
      bibBtn.click();
      await new Promise((r) => setTimeout(r, 50));

      return {
        isOpen,
        restoredFocus,
        statusText,
        copied: h.getCopied(),
      };
    })()`);

    expect(result.isOpen).toBe(true);
    expect(result.restoredFocus).toBe(true);
    expect(result.statusText).toContain(
      "Copied APA (7th) citation for Seeing Like a State.",
    );
    expect(result.copied[0]).toBe("Scott, J. C. (1998). Seeing Like a State.");
    expect(result.copied[1]).toContain("@book{scott1998seeing,");
  });

  it("shows partial-load notice and downloads valid .bib and .ris files from ExportReferencesControl", async () => {
    const result = await session.evaluate<{
      noteText: string;
      downloads: Array<{ filename: string; content: string; type: string }>;
    }>(`(async () => {
      const h = window.__citationsHarness;
      h.clearDownloads();
      const trigger = document.querySelector('[data-standalone-controls] button[data-card-action="export-references"]');
      if (!trigger) throw new Error("Missing Export references trigger");
      trigger.click();
      await new Promise((r) => setTimeout(r, 30));

      const panelId = trigger.getAttribute("aria-controls") || "";
      const panel = document.getElementById(panelId);
      const noteEl = panel && panel.querySelector("[data-export-references-note]");
      const noteText = noteEl ? (noteEl.textContent || "").trim() : "";

      const bibBtn = panel && panel.querySelector('[data-export-references-format="bibtex"]');
      if (!bibBtn) throw new Error("Missing .bib button");
      bibBtn.click();
      await new Promise((r) => setTimeout(r, 50));

      trigger.click();
      await new Promise((r) => setTimeout(r, 30));
      const risBtn = panel && panel.querySelector('[data-export-references-format="ris"]');
      if (!risBtn) throw new Error("Missing .ris button");
      risBtn.click();
      await new Promise((r) => setTimeout(r, 50));

      return {
        noteText,
        downloads: h.getDownloads(),
      };
    })()`);

    expect(result.noteText).toContain(
      "Exports 2 currently loaded of 25 matching books.",
    );
    expect(result.downloads).toHaveLength(2);
    expect(result.downloads[0].filename).toMatch(
      /^filtered-reading-history-\d{4}-\d{2}-\d{2}\.bib$/,
    );
    expect(result.downloads[0].content).toContain("@book{scott1998seeing,");
    expect(result.downloads[0].content).toContain("@book{graeber2021dawn,");
    expect(result.downloads[1].filename).toMatch(
      /^filtered-reading-history-\d{4}-\d{2}-\d{2}\.ris$/,
    );
    expect(result.downloads[1].content).toContain("TY  - BOOK");
    expect(result.downloads[1].content).toContain("TI  - Seeing Like a State");
  });

  it("supports Copy bibliography, .bib/.ris export, and per-book Cite inside CustomListsPanel", async () => {
    const result = await session.evaluate<{
      copied: string[];
      downloads: Array<{ filename: string; content: string; type: string }>;
    }>(`(async () => {
      const h = window.__citationsHarness;
      h.clearCopied();
      h.clearDownloads();

      const copyBibBtn = document.querySelector("[data-custom-list-copy-bibliography-btn]");
      if (!copyBibBtn) throw new Error("Missing Copy bibliography button");
      copyBibBtn.click();
      await new Promise((r) => setTimeout(r, 50));

      const exportTrigger = document.querySelector('[data-personal-lists-host] button[data-card-action="export-references"]');
      if (!exportTrigger) throw new Error("Missing Personal List Export trigger");
      exportTrigger.click();
      await new Promise((r) => setTimeout(r, 30));

      const exportPanel = document.getElementById(exportTrigger.getAttribute("aria-controls") || "");
      const bibBtn = exportPanel && exportPanel.querySelector('[data-export-references-format="bibtex"]');
      if (bibBtn) bibBtn.click();
      await new Promise((r) => setTimeout(r, 50));

      const citeBtn = document.querySelector('[data-custom-list-item="101"] button[data-card-action="cite"]');
      if (!citeBtn) throw new Error("Missing Personal List item Cite button");
      citeBtn.click();
      await new Promise((r) => setTimeout(r, 30));
      const citePanel = document.getElementById(citeBtn.getAttribute("aria-controls") || "");
      const mlaBtn = citePanel && citePanel.querySelector('[data-copy-citation-format="mla"]');
      if (mlaBtn) mlaBtn.click();
      await new Promise((r) => setTimeout(r, 50));

      return {
        copied: h.getCopied(),
        downloads: h.getDownloads(),
      };
    })()`);

    expect(result.copied[0]).toContain(
      "Scott, J. C. (n.d.). Seeing Like a State.",
    );
    expect(result.copied[0]).toContain(
      "Graeber, D., & Wengrow, D. (n.d.). The Dawn of Everything.",
    );
    expect(result.copied[1]).toBe("Scott, James C. Seeing Like a State.");
    expect(result.downloads).toHaveLength(1);
    expect(result.downloads[0].filename).toMatch(
      /^nonfiction-research-2026-\d{4}-\d{2}-\d{2}\.bib$/,
    );
    expect(result.downloads[0].content).toContain("isbn = {9780300078152}");
  });
});
