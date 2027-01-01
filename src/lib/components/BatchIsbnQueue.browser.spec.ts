import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "./svelte-dom-test-harness";

describe("Continuous ISBN scanner and Batch ISBN staging queue in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/__batch_isbn_browser_entry.ts",
      includeTailwindAndLayoutCss: true,
      files: {
        "src/lib/components/__BatchIsbnHarness.svelte": `
          <script lang="ts">
            import IsbnScannerModal from "#lib/components/IsbnScannerModal.svelte";
            import BatchIsbnQueue from "#lib/components/reader/BatchIsbnQueue.svelte";
            import type { BatchIsbnResolvedPayload } from "#lib/batch-isbn-queue.js";

            let scannerOpen = $state(false);
            let profileId = $state<string | null>("profile-a");
            let queueCount = $state(0);
            let detectedLog = $state<string[]>([]);
            let closeReasons = $state<string[]>([]);
            let peakResolveConcurrency = $state(0);
            let currentResolveConcurrency = 0;
            let failCommitOnceFor = new Set<string>(["9791032305690"]);
            let omitCommitResultFor = new Set<string>();
            let holdResolveFor = new Set<string>();
            const pendingResolvers = new Map<string, () => void>();
            let resolveCalls = $state<string[]>([]);
            let lastCommitPayload = $state<unknown>(null);

            let queueRef = $state<{
              enqueueScannedIsbn: (isbn: string) => {
                status: "queued" | "duplicate";
                count: number;
                message: string;
              };
            } | null>(null);

            const catalog: Record<string, BatchIsbnResolvedPayload> = {
              "9780441172719": {
                isbn: "9780441172719",
                candidate_id: 101,
                title: "Dune",
                author: "Frank Herbert",
                cover_url: "",
                isbn13: "9780441172719",
                isbn10: "0441172717",
                release_date: "1965",
                date_kind: "year",
                library_status: null,
                library_rating: null,
                score: 92,
                verdict: "Strong match",
              },
              "9791032305690": {
                isbn: "9791032305690",
                candidate_id: 102,
                title: "The Left Hand of Darkness",
                author: "Ursula K. Le Guin",
                cover_url: "",
                isbn13: "9791032305690",
                isbn10: "",
                release_date: "1969",
                date_kind: "year",
                library_status: null,
                library_rating: null,
                score: 88,
                verdict: "Strong match",
              },
              "9780316769488": {
                isbn: "9780316769488",
                candidate_id: 103,
                title: "The Catcher in the Rye",
                author: "J. D. Salinger",
                cover_url: "",
                isbn13: "9780316769488",
                isbn10: "0316769487",
                release_date: "1951",
                date_kind: "year",
                library_status: "read",
                library_rating: 4,
                score: 70,
                verdict: "Solid match",
              },
              "9780141439518": {
                isbn: "9780141439518",
                candidate_id: 104,
                title: "Pride and Prejudice",
                author: "Jane Austen",
                cover_url: "",
                isbn13: "9780141439518",
                isbn10: "0141439513",
                release_date: "1813",
                date_kind: "year",
                library_status: null,
                library_rating: null,
                score: 81,
                verdict: "Strong match",
              },
            };

            async function mockResolveIsbn(isbn: string): Promise<BatchIsbnResolvedPayload> {
              resolveCalls = [...resolveCalls, isbn];
              currentResolveConcurrency += 1;
              if (currentResolveConcurrency > peakResolveConcurrency) {
                peakResolveConcurrency = currentResolveConcurrency;
              }
              if (holdResolveFor.has(isbn)) {
                await new Promise<void>((resolve) => {
                  pendingResolvers.set(isbn, resolve);
                });
              } else {
                await new Promise((resolve) => setTimeout(resolve, 40));
              }
              currentResolveConcurrency -= 1;
              const match = catalog[isbn];
              if (!match) {
                throw new Error("No catalog record was found for that ISBN.");
              }
              return match;
            }

            async function mockCommitBatch(payload: {
              destination: "shortlist" | "read";
              defaults: {
                owned: boolean;
                book_format: "print" | "ebook" | "audiobook" | null;
                shelf_location: string | null;
                acquisition_source: string | null;
                tags: string[];
              };
              items: Array<{ isbn: string; candidate_id: number; skip: boolean }>;
            }) {
              lastCommitPayload = payload;
              const results = payload.items
                .filter((item) => !omitCommitResultFor.has(item.isbn))
                .map((item) => {
                  if (item.skip) {
                    return {
                      isbn: item.isbn,
                      candidate_id: item.candidate_id,
                      status: "skipped" as const,
                      message: "Skipped (already in library).",
                    };
                  }
                  if (failCommitOnceFor.has(item.isbn)) {
                    failCommitOnceFor.delete(item.isbn);
                    return {
                      isbn: item.isbn,
                      candidate_id: item.candidate_id,
                      status: "failed" as const,
                      message:
                        "Temporary engine error. Metadata or tags may have been partially saved.",
                    };
                  }
                  return {
                    isbn: item.isbn,
                    candidate_id: item.candidate_id,
                    status: "added" as const,
                    message:
                      payload.destination === "shortlist"
                        ? "Added to Shortlist."
                        : "Marked as Read.",
                    library_status:
                      payload.destination === "shortlist"
                        ? ("saved" as const)
                        : ("read" as const),
                  };
                });
              const addedCount = results.filter((r) => r.status === "added").length;
              const skippedCount = results.filter((r) => r.status === "skipped").length;
              const failedCount = results.filter((r) => r.status === "failed").length;
              return {
                message: \`\${addedCount} added, \${skippedCount} skipped, \${failedCount} failed.\${failedCount > 0 ? " Metadata or tags may have been partially saved for failed books." : ""}\`,
                commit: {
                  destination: payload.destination,
                  addedCount,
                  skippedCount,
                  failedCount,
                  results,
                },
              };
            }

            (window as any).__batchHarness = {
              setProfileId: (next: string | null) => {
                profileId = next;
              },
              setOmitCommitResultFor: (isbns: string[]) => {
                omitCommitResultFor = new Set(isbns);
              },
              setHoldResolveFor: (isbns: string[]) => {
                holdResolveFor = new Set(isbns);
              },
              releaseHeldResolve: (isbn: string) => {
                const fn = pendingResolvers.get(isbn);
                pendingResolvers.delete(isbn);
                fn?.();
              },
              resetResolveCalls: () => {
                resolveCalls = [];
              },
              getState: () => ({
                profileId,
                scannerOpen,
                queueCount,
                detectedLog: [...detectedLog],
                closeReasons: [...closeReasons],
                peakResolveConcurrency,
                resolveCalls: [...resolveCalls],
                lastCommitPayload: lastCommitPayload ? JSON.parse(JSON.stringify(lastCommitPayload)) : null,
              }),
            };
          </script>

          <main class="mx-auto max-w-4xl p-6">
            <BatchIsbnQueue
              bind:this={queueRef}
              {profileId}
              canScanIsbn={true}
              onOpenScanner={() => {
                scannerOpen = true;
              }}
              onQueueCountChange={(count) => {
                queueCount = count;
              }}
              resolveIsbn={mockResolveIsbn}
              commitBatch={mockCommitBatch}
            />
          </main>

          <IsbnScannerModal
            open={scannerOpen}
            mode="continuous"
            scannedCount={queueCount}
            continuousCountLabel="queued"
            cooldownMs={1500}
            onDetected={(isbn) => {
              detectedLog = [...detectedLog, isbn];
              return queueRef?.enqueueScannedIsbn(isbn);
            }}
            onClose={(reason) => {
              scannerOpen = false;
              closeReasons = [...closeReasons, String(reason ?? "")];
            }}
          />
        `,
        "src/lib/components/__batch_isbn_browser_entry.ts": `
          import "../../routes/layout.css";
          import { mount } from "svelte";
          import Harness from "./__BatchIsbnHarness.svelte";

          mount(Harness, {
            target: document.getElementById("app")!,
          });
        `,
      },
    });

    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  async function waitFor(expression: string, timeoutMs = 5000): Promise<void> {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const matched = await session.evaluate<boolean>(`Boolean(${expression})`);
      if (matched) return;
      await new Promise((resolve) => setTimeout(resolve, 25));
    }
    throw new Error(`Timed out waiting for: ${expression}`);
  }

  it("keeps camera active across multiple continuous scans, enforces per-ISBN cooldown, and closes on Done", async () => {
    await session.evaluate(`(() => {
      let stoppedTracks = 0;
      const detectQueue = [
        [{ rawValue: "9780441172719", format: "ean_13" }],
        [{ rawValue: "9780441172719", format: "ean_13" }], // immediate duplicate within cooldown
        [{ rawValue: "9791032305690", format: "ean_13" }],
        [],
      ];
      let detectIndex = 0;
      (window).__stoppedTracks = () => stoppedTracks;
      (window).BarcodeDetector = class FakeBarcodeDetector {
        static async getSupportedFormats() { return ["ean_13"]; }
        async detect() {
          const next = detectQueue[Math.min(detectIndex, detectQueue.length - 1)];
          detectIndex += 1;
          return next;
        }
      };
      Object.defineProperty(navigator, "mediaDevices", {
        configurable: true,
        value: {
          getUserMedia: async () => ({
            getTracks: () => [{ stop: () => { stoppedTracks += 1; } }],
          }),
        },
      });
      Object.defineProperty(window, "isSecureContext", {
        configurable: true,
        value: true,
      });
      Object.defineProperty(HTMLMediaElement.prototype, "srcObject", {
        configurable: true,
        get() { return this.__fakeSrcObject ?? null; },
        set(val) { this.__fakeSrcObject = val; },
      });
      Object.defineProperty(HTMLMediaElement.prototype, "readyState", {
        configurable: true,
        get() { return 4; },
      });
      HTMLMediaElement.prototype.play = async function() {};
      HTMLMediaElement.prototype.pause = function() {};
    })()`);

    await session.evaluate(`document.querySelector('[data-batch-scan-stack]').click()`);

    await waitFor(
      `window.__batchHarness.getState().detectedLog.length === 2`,
      5000,
    );

    const midState = await session.evaluate<{
      scannerOpen: boolean;
      detectedLog: string[];
      stoppedTracks: number;
      queuedText: string;
    }>(`({
      scannerOpen: window.__batchHarness.getState().scannerOpen,
      detectedLog: window.__batchHarness.getState().detectedLog,
      stoppedTracks: window.__stoppedTracks(),
      queuedText: document.querySelector('[data-scanner-queued-count]')?.textContent?.trim() ?? "",
    })`);

    expect(midState.scannerOpen).toBe(true);
    expect(midState.detectedLog).toEqual(["9780441172719", "9791032305690"]);
    expect(midState.stoppedTracks).toBe(0);
    expect(midState.queuedText.replace(/\s+/g, " ")).toContain("2 books queued");

    await session.evaluate(`document.querySelector('[data-scanner-done]').click()`);
    await waitFor(`!window.__batchHarness.getState().scannerOpen`, 3000);

    const afterDone = await session.evaluate<{
      closeReasons: string[];
      stoppedTracks: number;
    }>(`({
      closeReasons: window.__batchHarness.getState().closeReasons,
      stoppedTracks: window.__stoppedTracks(),
    })`);
    expect(afterDone.closeReasons).toEqual(["done"]);
    expect(afterDone.stoppedTracks).toBeGreaterThanOrEqual(1);
  });

  it("stages mixed valid/duplicate/invalid ISBNs, caps resolve concurrency at 3, applies defaults, and retries partial failures", async () => {
    // Stage 4 more entries via textarea: 1 duplicate, 1 already-in-library, 1 valid, 1 unresolved, 1 invalid checksum
    await session.evaluate(`(() => {
      const shelfInput = document.querySelector('[data-batch-default="shelf_location"]');
      shelfInput.value = "Living room > Shelf 2";
      shelfInput.dispatchEvent(new Event("input", { bubbles: true }));

      const sourceInput = document.querySelector('[data-batch-default="acquisition_source"]');
      sourceInput.value = "Local bookstore";
      sourceInput.dispatchEvent(new Event("input", { bubbles: true }));

      const tagsInput = document.querySelector('[data-batch-default="tags"]');
      tagsInput.value = "sci-fi, stack-import";
      tagsInput.dispatchEvent(new Event("input", { bubbles: true }));

      const textarea = document.querySelector('[data-batch-isbn-input]');
      textarea.value = [
        "0441172717",       // duplicate of 9780441172719 already in queue
        "9780316769488",    // already read in library
        "9780141439518",    // valid new book
        "9780596520687",    // valid checksum but unresolved in mock catalog
        "9780441172710",    // invalid checksum
      ].join("\\n");
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector('[data-batch-add-isbns]').click();
    })()`);

    await waitFor(
      `document.querySelectorAll('[data-row-status="resolving"], [data-row-status="queued"]').length === 0`,
      5000,
    );

    const queueSnapshot = await session.evaluate<{
      invalidAlert: string;
      duplicateNotice: string;
      peakConcurrency: number;
      rows: Array<{ isbn: string; status: string; libraryStatus: string | null; skipChecked: boolean }>;
    }>(`({
      invalidAlert: document.querySelector('[data-batch-invalid-alert]')?.textContent?.trim() ?? "",
      duplicateNotice: document.querySelector('[data-batch-duplicate-notice]')?.textContent?.trim() ?? "",
      peakConcurrency: window.__batchHarness.getState().peakResolveConcurrency,
      rows: [...document.querySelectorAll('[data-batch-queue-row]')].map((el) => ({
        isbn: el.getAttribute('data-batch-queue-row'),
        status: el.getAttribute('data-row-status'),
        libraryStatus: el.querySelector('[data-batch-library-status]')?.getAttribute('data-batch-library-status') ?? null,
        skipChecked: Boolean(el.querySelector('[data-batch-skip-toggle]')?.checked),
      })),
    })`);

    expect(queueSnapshot.invalidAlert).toContain("9780441172710");
    expect(queueSnapshot.duplicateNotice).toContain("1 duplicate");
    expect(queueSnapshot.peakConcurrency).toBeLessThanOrEqual(3);
    expect(queueSnapshot.rows).toEqual([
      { isbn: "9780441172719", status: "resolved", libraryStatus: null, skipChecked: false },
      { isbn: "9791032305690", status: "resolved", libraryStatus: null, skipChecked: false },
      { isbn: "9780316769488", status: "resolved", libraryStatus: "read", skipChecked: true },
      { isbn: "9780141439518", status: "resolved", libraryStatus: null, skipChecked: false },
      { isbn: "9780596520687", status: "unresolved", libraryStatus: null, skipChecked: false },
    ]);

    // Remove the unresolved item and commit the remaining 4
    await session.evaluate(`document.querySelector('[data-batch-remove="9780596520687"]').click()`);
    await session.evaluate(`document.querySelector('[data-batch-commit-btn]').click()`);

    await waitFor(
      `document.querySelector('[data-batch-commit-summary]') !== null`,
      3000,
    );

    const afterCommit = await session.evaluate<{
      summary: string;
      failedItemMessage: string;
      lastPayload: {
        destination: string;
        defaults: { owned: boolean; book_format: string; shelf_location: string; acquisition_source: string; tags: string[] };
      };
      statuses: Record<string, string>;
    }>(`({
      summary: document.querySelector('[data-batch-commit-summary]')?.textContent?.trim() ?? "",
      failedItemMessage: document.querySelector('[data-batch-queue-row="9791032305690"] [role="alert"]')?.textContent?.trim() ?? "",
      lastPayload: window.__batchHarness.getState().lastCommitPayload,
      statuses: Object.fromEntries(
        [...document.querySelectorAll('[data-batch-queue-row]')].map((el) => [
          el.getAttribute('data-batch-queue-row'),
          el.getAttribute('data-row-status'),
        ]),
      ),
    })`);

    expect(afterCommit.lastPayload.destination).toBe("shortlist");
    expect(afterCommit.lastPayload.defaults).toEqual({
      owned: true,
      book_format: "print",
      shelf_location: "Living room > Shelf 2",
      acquisition_source: "Local bookstore",
      tags: ["sci-fi", "stack-import"],
    });
    expect(afterCommit.summary).toContain(
      "Metadata or tags may have been partially saved for failed books.",
    );
    expect(afterCommit.failedItemMessage).toContain(
      "Metadata or tags may have been partially saved.",
    );
    expect(afterCommit.statuses).toEqual({
      "9780441172719": "added",
      "9791032305690": "failed",
      "9780316769488": "skipped",
      "9780141439518": "added",
    });

    // Retry only the failed item and confirm it succeeds without losing the rest
    await session.evaluate(`document.querySelector('[data-batch-retry-commit="9791032305690"]').click()`);
    await waitFor(
      `document.querySelector('[data-batch-queue-row="9791032305690"]')?.getAttribute('data-row-status') === 'added'`,
      3000,
    );

    // Verify WCAG 320px reflow has no horizontal overflow
    await session.setViewport(320, 720);
    const overflow = await session.evaluate<{ scrollWidth: number; clientWidth: number }>(
      `({ scrollWidth: document.documentElement.scrollWidth, clientWidth: document.documentElement.clientWidth })`,
    );
    expect(overflow.scrollWidth).toBeLessThanOrEqual(overflow.clientWidth);
  });

  it("guards against missing commit results so no row remains stuck in Saving…", async () => {
    await session.setViewport(1280, 900);
    await session.evaluate(`(() => {
      window.__batchHarness.setProfileId("profile-missing-result");
      window.__batchHarness.setOmitCommitResultFor(["9780141439518"]);
    })()`);
    await waitFor(`document.querySelectorAll('[data-batch-queue-row]').length === 0`, 3000);

    await session.evaluate(`(() => {
      const textarea = document.querySelector('[data-batch-isbn-input]');
      textarea.value = "9780441172719\\n9780141439518";
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector('[data-batch-add-isbns]').click();
    })()`);

    await waitFor(
      `document.querySelectorAll('[data-row-status="resolved"]').length === 2`,
      5000,
    );

    await session.evaluate(`document.querySelector('[data-batch-commit-btn]').click()`);
    await waitFor(
      `document.querySelectorAll('[data-row-status="committing"]').length === 0 && document.querySelector('[data-batch-commit-summary]') !== null`,
      3000,
    );

    const statuses = await session.evaluate<Record<string, string>>(
      `Object.fromEntries([...document.querySelectorAll('[data-batch-queue-row]')].map((el) => [el.getAttribute('data-batch-queue-row'), el.getAttribute('data-row-status')]))`,
    );
    expect(statuses).toEqual({
      "9780441172719": "added",
      "9780141439518": "failed",
    });
    await session.evaluate(`window.__batchHarness.setOmitCommitResultFor([])`);
  });

  it("resets queue, cancels pending lookups, clears notices, and ignores stale in-flight resolutions when profileId changes", async () => {
    await session.evaluate(`(() => {
      window.__batchHarness.setProfileId("profile-switch-a");
      window.__batchHarness.resetResolveCalls();
      window.__batchHarness.setHoldResolveFor(["9780441172719", "9791032305690", "9780316769488"]);
    })()`);
    await waitFor(`document.querySelectorAll('[data-batch-queue-row]').length === 0`, 3000);

    // Stage 4 valid ISBNs (3 active in-flight + 1 pending in resolvePool) plus 1 invalid ISBN for notice
    await session.evaluate(`(() => {
      const textarea = document.querySelector('[data-batch-isbn-input]');
      textarea.value = "9780441172719\\n9791032305690\\n9780316769488\\n9780141439518\\n9780441172710";
      textarea.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector('[data-batch-add-isbns]').click();
    })()`);

    await waitFor(
      `document.querySelectorAll('[data-batch-queue-row]').length === 4 && document.querySelector('[data-batch-invalid-alert]') !== null`,
      3000,
    );

    // Switch profile while first 3 lookups are in-flight and 4th is pending
    await session.evaluate(`window.__batchHarness.setProfileId("profile-switch-b")`);
    await waitFor(
      `document.querySelectorAll('[data-batch-queue-row]').length === 0 && window.__batchHarness.getState().queueCount === 0`,
      3000,
    );

    const afterSwitch = await session.evaluate<{
      rowCount: number;
      invalidAlert: string;
      duplicateNotice: string;
    }>(`({
      rowCount: document.querySelectorAll('[data-batch-queue-row]').length,
      invalidAlert: document.querySelector('[data-batch-invalid-alert]')?.textContent?.trim() ?? "",
      duplicateNotice: document.querySelector('[data-batch-duplicate-notice]')?.textContent?.trim() ?? "",
    })`);
    expect(afterSwitch.rowCount).toBe(0);
    expect(afterSwitch.invalidAlert).toBe("");
    expect(afterSwitch.duplicateNotice).toBe("");

    // Release stale in-flight resolutions from profile-switch-a and confirm they are ignored
    await session.evaluate(`(() => {
      window.__batchHarness.setHoldResolveFor([]);
      window.__batchHarness.releaseHeldResolve("9780441172719");
      window.__batchHarness.releaseHeldResolve("9791032305690");
      window.__batchHarness.releaseHeldResolve("9780316769488");
    })()`);
    await new Promise((resolve) => setTimeout(resolve, 100));

    const postRelease = await session.evaluate<{
      rowCount: number;
      resolveCalls: string[];
    }>(`({
      rowCount: document.querySelectorAll('[data-batch-queue-row]').length,
      resolveCalls: window.__batchHarness.getState().resolveCalls,
    })`);
    expect(postRelease.rowCount).toBe(0);
    // 4th ISBN (9780141439518) was pending in resolvePool and must have been cancelled
    expect(postRelease.resolveCalls).not.toContain("9780141439518");
  });
});
