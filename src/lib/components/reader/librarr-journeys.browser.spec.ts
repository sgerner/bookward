import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("LibrarrModal live SSE search, Retry keyboard focus retention, and partial bulk retry closure", () => {
  let session: CdpBrowserSession;
  let searchMode: "error" | "stream" = "error";
  let failSecondDownload = true;
  let handoffsResponse: {
    candidate_id: number;
    handoffs: Array<Record<string, unknown>>;
    result_identities: string[];
  } | null = null;
  const downloadAttempts: string[] = [];

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_librarr_journey_entry.svelte.ts",
      files: {
        "src/lib/components/reader/__virtual_LibrarrJourneyHost.svelte": `
          <script lang="ts">
            import LibrarrModal from "./LibrarrModal.svelte";
            import type { PageBook } from "./types.js";

            const targetBook: PageBook = {
              id: 501,
              title: "Children of Time",
              author: "Adrian Tchaikovsky",
              synopsis: "Uplifted spiders build a civilization.",
              cover_url: "",
              source_url: "https://books.example/501",
              source_id: 1,
              source_name: "Curated",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "2015-06-04",
              published_kind: "published",
              genres: ["Science Fiction"],
              series_label: null,
              score: 97,
              metadata_confidence: 0.96,
              explanation: ["High affinity sci-fi"],
              reason: "High affinity sci-fi",
              status: "recommended",
              recommendation_run_id: "run-librarr-501",
            };

            let modalOpen = $state(false);
            let searchTrigger = $state(0);
            let openerEl = $state<HTMLButtonElement | null>(null);
            const announcements: string[] = [];
            const importedIds: unknown[] = [];

            function launchSearch() {
              searchTrigger += 1;
              modalOpen = true;
            }

            Object.assign(window, {
              __librarrHost: {
                isOpen: () => modalOpen,
                getAnnouncements: () => [...announcements],
                getImportedIds: () => [...importedIds],
              },
            });
          </script>

          <main id="main-content">
            <button
              id="open-librarr-trigger"
              bind:this={openerEl}
              type="button"
              onclick={launchSearch}
            >Find in Librarr: Children of Time</button>
          </main>

          <LibrarrModal
            open={modalOpen}
            book={modalOpen ? targetBook : null}
            {searchTrigger}
            configuredMediaType="ebook"
            opener={openerEl}
            profileId="profile-librarr-1"
            view="discover"
            profileHeaders={{ "x-bookward-profile": "profile-librarr-1" }}
            getRunId={() => "run-librarr-501"}
            recordBookEvent={() => {}}
            announceActionSuccess={(msg) => announcements.push(msg)}
            onBookImported={(candidate) => importedIds.push(candidate?.id ?? null)}
            motionDuration={(ms) => ms}
            onClose={() => {
              modalOpen = false;
            }}
          />
        `,
        "src/lib/components/reader/__virtual_librarr_journey_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import LibrarrJourneyHost from "./__virtual_LibrarrJourneyHost.svelte";

          mount(LibrarrJourneyHost, { target: document.getElementById("app")! });
          (window as unknown as Record<string, unknown>).__flush = flushSync;
        `,
      },
    });

    session = await CdpBrowserSession.launch(
      { width: 1280, height: 900 },
      {
        onRequest: async (req) => {
          if (req.url.pathname === "/api/librarr/handoffs") {
            return {
              status: 200,
              headers: { "content-type": "application/json; charset=utf-8" },
              body: JSON.stringify(
                handoffsResponse ?? {
                  candidate_id: 501,
                  handoffs: [],
                  result_identities: [],
                },
              ),
            };
          }

          if (req.url.pathname === "/api/librarr/search/stream") {
            if (searchMode === "error") {
              return {
                status: 503,
                headers: { "content-type": "application/json; charset=utf-8" },
                body: JSON.stringify({
                  message: "Librarr indexer temporarily unreachable.",
                }),
              };
            }
            const sseFrames = [
              `event: results\ndata: ${JSON.stringify({
                results: [
                  {
                    id: "ed-epub-1",
                    title: "Children of Time (EPUB)",
                    author: "Adrian Tchaikovsky",
                    media_type: "ebook",
                    score: 96,
                  },
                ],
              })}\n\n`,
              `event: results\ndata: ${JSON.stringify({
                results: [
                  {
                    id: "ed-epub-1",
                    title: "Children of Time (EPUB)",
                    author: "Adrian Tchaikovsky",
                    media_type: "ebook",
                    score: 96,
                  },
                  {
                    id: "ed-azw3-2",
                    title: "Children of Time (Deluxe Edition)",
                    author: "Adrian Tchaikovsky",
                    media_type: "ebook",
                    score: 92,
                  },
                  {
                    id: "ed-low-3",
                    title: "Children of Time Study Guide",
                    author: "Summary Press",
                    media_type: "ebook",
                    score: 64,
                  },
                ],
              })}\n\n`,
              `event: complete\ndata: {}\n\n`,
            ].join("");
            return {
              status: 200,
              headers: {
                "content-type": "text/event-stream; charset=utf-8",
                "cache-control": "no-cache",
              },
              body: sseFrames,
            };
          }

          if (req.url.pathname === "/api/librarr/download" && req.method === "POST") {
            const payload = JSON.parse(req.postData ?? "{}") as {
              result?: { id?: string; title?: string };
            };
            const editionId = String(payload.result?.id ?? "");
            downloadAttempts.push(editionId);
            if (editionId === "ed-azw3-2" && failSecondDownload) {
              return {
                status: 503,
                headers: { "content-type": "application/json; charset=utf-8" },
                body: JSON.stringify({
                  message: "Indexer slot busy for Deluxe Edition.",
                }),
              };
            }
            return {
              status: 200,
              headers: { "content-type": "application/json; charset=utf-8" },
              body: JSON.stringify({
                ok: true,
                candidate: { id: 501, status: "imported" },
              }),
            };
          }

          return null;
        },
      },
    );
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  it("retains keyboard focus on Retry unmount, streams SSE search results via Fetch.requestPaused, and skips already-added items on bulk retry", async () => {
    // 1. Open LibrarrModal while stream endpoint returns 503
    searchMode = "error";
    await session.evaluate(`(async () => {
      const trigger = document.getElementById("open-librarr-trigger");
      trigger.focus();
      trigger.click();
      for (let i = 0; i < 40 && !document.querySelector('dialog[open] [role="alert"] button'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
    })()`);

    const initialErrorText = await session.evaluate<string>(
      `document.querySelector('dialog[open] [role="alert"]')?.textContent?.trim() ?? ""`,
    );
    expect(initialErrorText).toContain("Librarr indexer temporarily unreachable.");

    // 2. Focus Retry button inside the error alert, switch to live SSE stream, and press Enter
    searchMode = "stream";
    await session.evaluate(`(() => {
      const retryBtn = Array.from(document.querySelectorAll('dialog[open] [role="alert"] button')).find(
        (b) => b.textContent?.includes("Retry"),
      );
      retryBtn.focus();
    })()`);

    await session.pressKey("Enter");

    const postRetryState = await session.evaluate<{
      focusStayedInsideDialog: boolean;
      activeTag: string;
      resultCount: number;
      bulkBannerText: string;
    }>(`(async () => {
      const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
      const immediateFocusInside = dialog.contains(document.activeElement) && document.activeElement !== document.body;
      for (let i = 0; i < 40 && !Array.from(dialog.querySelectorAll("button")).some((b) => b.textContent?.includes("Add high-confidence matches")); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const finalFocusInside = dialog.contains(document.activeElement) && document.activeElement !== document.body;
      const bulkBtn = Array.from(dialog.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Add high-confidence matches"),
      );
      return {
        focusStayedInsideDialog: immediateFocusInside && finalFocusInside,
        activeTag: document.activeElement?.tagName ?? "",
        resultCount: dialog.querySelectorAll("article").length,
        bulkBannerText: bulkBtn?.parentElement?.textContent?.replace(/\\s+/g, " ").trim() ?? "",
      };
    })()`);

    expect(postRetryState.focusStayedInsideDialog).toBe(true);
    expect(postRetryState.activeTag).toBe("BUTTON");
    expect(postRetryState.resultCount).toBe(3);
    expect(postRetryState.bulkBannerText).toContain("2 high-confidence matches");

    // 3. First bulk add: ed-epub-1 succeeds, ed-azw3-2 fails with 503
    downloadAttempts.length = 0;
    failSecondDownload = true;
    const partialBulkOutcome = await session.evaluate<{
      stillOpen: boolean;
      alertText: string;
      successBannerText: string;
      remainingBannerText: string;
    }>(`(async () => {
      const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
      const bulkBtn = Array.from(dialog.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Add high-confidence matches"),
      );
      bulkBtn.click();
      for (let i = 0; i < 40 && !dialog.querySelector('[role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const nextBulkBtn = Array.from(dialog.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Add high-confidence matches"),
      );
      return {
        stillOpen: window.__librarrHost.isOpen(),
        alertText: dialog.querySelector('[role="alert"]')?.textContent?.trim() ?? "",
        successBannerText: dialog.querySelector(".preset-tonal-success")?.textContent?.trim() ?? "",
        remainingBannerText: nextBulkBtn?.parentElement?.textContent?.replace(/\\s+/g, " ").trim() ?? "",
      };
    })()`);

    expect(downloadAttempts).toEqual(["ed-epub-1", "ed-azw3-2"]);
    expect(partialBulkOutcome.stillOpen).toBe(true);
    expect(partialBulkOutcome.successBannerText).toContain("1 high-confidence match added.");
    expect(partialBulkOutcome.alertText).toContain("1 match could not be added.");
    expect(partialBulkOutcome.remainingBannerText).toContain("1 high-confidence match");

    // 4. Retry bulk add after recovery: must ONLY submit ed-azw3-2 (skipping ed-epub-1) and close the modal!
    downloadAttempts.length = 0;
    failSecondDownload = false;
    const finalBulkOutcome = await session.evaluate<{
      isOpen: boolean;
      announcements: string[];
      restoredTriggerFocus: boolean;
    }>(`(async () => {
      const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
      const bulkBtn = Array.from(dialog.querySelectorAll("button")).find((b) =>
        b.textContent?.includes("Add high-confidence matches"),
      );
      bulkBtn.click();
      for (let i = 0; i < 40 && window.__librarrHost.isOpen(); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 25));
      return {
        isOpen: window.__librarrHost.isOpen(),
        announcements: window.__librarrHost.getAnnouncements(),
        restoredTriggerFocus: document.activeElement?.id === "open-librarr-trigger",
      };
    })()`);

    expect(downloadAttempts).toEqual(["ed-azw3-2"]);
    expect(finalBulkOutcome).toEqual({
      isOpen: false,
      announcements: ["1 high-confidence match added to Librarr."],
      restoredTriggerFocus: true,
    });
  });

  it("hydrates persistent handoff banner and Requested badges across reopen and keeps alternate format requestable", async () => {
    searchMode = "stream";
    handoffsResponse = {
      candidate_id: 501,
      handoffs: [
        {
          id: 10,
          candidate_id: 501,
          media_type: "ebook",
          handoff_kind: "download",
          result_identity: "ebook:ed-epub-1",
          result_title: "Children of Time (EPUB)",
          updated_at: "2026-12-07 18:00:00",
        },
      ],
      result_identities: ["ebook:ed-epub-1"],
    };

    const hydrated = await session.evaluate<{
      bannerText: string;
      requestedBadges: number;
      firstActionDisabled: string | null;
      firstActionText: string;
      secondActionDisabled: string | null;
      altFormatFirstActionDisabled: string | null;
    }>(`(async () => {
      const trigger = document.getElementById("open-librarr-trigger");
      trigger.click();
      for (let i = 0; i < 40 && !document.querySelector('dialog[open] [data-librarr-handoff-banner]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      for (let i = 0; i < 40 && document.querySelectorAll('dialog[open] article').length < 3; i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
      const bannerText = dialog.querySelector('[data-librarr-handoff-banner]')?.textContent?.replace(/\\s+/g, " ").trim() ?? "";
      const requestedBadges = dialog.querySelectorAll('[data-librarr-requested-badge]').length;
      const actions = Array.from(dialog.querySelectorAll('[data-librarr-result-action]'));
      const firstActionDisabled = actions[0]?.getAttribute("aria-disabled") ?? null;
      const firstActionText = actions[0]?.textContent?.trim() ?? "";
      const secondActionDisabled = actions[1]?.getAttribute("aria-disabled") ?? null;

      // Switch to alternate format (audiobook) — banner stays visible while audiobook results remain requestable
      const select = dialog.querySelector('#librarr-media-type');
      select.value = "audiobook";
      select.dispatchEvent(new Event("change", { bubbles: true }));
      for (let i = 0; i < 40 && dialog.querySelectorAll('article').length < 3; i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 40));
      const altActions = Array.from(dialog.querySelectorAll('[data-librarr-result-action]'));
      const altFormatFirstActionDisabled = altActions[0]?.getAttribute("aria-disabled") ?? null;
      return {
        bannerText,
        requestedBadges,
        firstActionDisabled,
        firstActionText,
        secondActionDisabled,
        altFormatFirstActionDisabled,
      };
    })()`);

    expect(hydrated.bannerText).toContain("Previously sent to Librarr:");
    expect(hydrated.bannerText).toContain("Ebook downloaded");
    expect(hydrated.requestedBadges).toBeGreaterThanOrEqual(1);
    expect(hydrated.firstActionDisabled).toBe("true");
    expect(hydrated.firstActionText).toContain("Requested");
    expect(hydrated.altFormatFirstActionDisabled).toBe("false");
  });
});
