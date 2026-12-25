import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("BookCoverPicker and BookCoverTrigger in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_cover_picker_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_CoverPickerHost.svelte": `
          <script lang="ts">
            import BookCoverTrigger from "../BookCoverTrigger.svelte";
            import BookCoverPicker from "./BookCoverPicker.svelte";

            let coverUrl = $state<string | null>(null);
            let detailsExpanded = $state(false);
            let pickerOpen = $state(false);
            const savedValues: Array<string | null> = [];
            (window as unknown as Record<string, unknown>).__savedCovers = savedValues;
            (window as unknown as Record<string, unknown>).__detailsExpanded = () => detailsExpanded;
          </script>

          <BookCoverTrigger
            id="cover-test-42"
            title="Piranesi"
            score={91.5}
            hasCover={Boolean(coverUrl)}
            expanded={detailsExpanded}
            ariaControls="rationale-42"
            onclick={() => {
              detailsExpanded = !detailsExpanded;
            }}
            onEditCover={() => {
              pickerOpen = !pickerOpen;
            }}
            editCoverExpanded={pickerOpen}
            editCoverControls="cover-picker-recommendation-42"
          />

          <BookCoverPicker
            itemId={42}
            scope="recommendation"
            bookTitle="Piranesi"
            bookAuthor="Susanna Clarke"
            isbn="9781635575637"
            coverUrl={coverUrl}
            open={pickerOpen}
            onOpenChange={(next) => {
              pickerOpen = next;
            }}
            onSave={async (nextCover) => {
              savedValues.push(nextCover);
              coverUrl = nextCover;
              return true;
            }}
          />
        `,
        "src/lib/components/reader/__virtual_cover_picker_entry.ts": `
          import { mount } from "svelte";
          import CoverPickerHost from "./__virtual_CoverPickerHost.svelte";

          mount(CoverPickerHost, { target: document.getElementById("app")! });
        `,
      },
    });
    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("keeps detail toggle and cover edit as non-nested sibling buttons, searches alternates, validates custom HTTPS URLs, and resets", async () => {
    const result = await session.evaluate<{
      nestedButtons: number;
      detailsToggled: boolean;
      searchUrls: string[];
      optionCount: number;
      rejectedMessage: string;
      previewSrc: string;
      savedCovers: Array<string | null>;
    }>(`(async () => {
      const searchUrls = [];
      const svgCover = "data:image/svg+xml," + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="80" height="120"><rect width="80" height="120" fill="#2563eb"/></svg>');
      window.fetch = async (url) => {
        searchUrls.push(String(url));
        return new Response(
          JSON.stringify({
            results: [
              {
                cover_url: "https://covers.openlibrary.org/b/id/5555-L.jpg",
                provider: "openlibrary",
                label: "Open Library · 2020",
                title: "Piranesi",
                author: "Susanna Clarke",
                isbn: "9781635575637",
                publish_year: 2020,
              },
            ],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      };

      const nestedButtons = document.querySelectorAll("button button").length;
      const detailBtn = document.querySelector('button[aria-controls="rationale-42"]');
      detailBtn.click();
      await new Promise((r) => setTimeout(r, 20));
      const detailsToggled = Boolean(window.__detailsExpanded());

      const editBtn = document.querySelector("[data-book-cover-edit-trigger]");
      editBtn.click();
      await new Promise((r) => setTimeout(r, 80));

      const optionBtns = document.querySelectorAll('[data-cover-option^="recommendation-42-"]');
      const optionCount = optionBtns.length;
      optionBtns[0].click();
      await new Promise((r) => setTimeout(r, 40));

      // Re-open to test custom URL validation, preview, save, and reset
      editBtn.click();
      await new Promise((r) => setTimeout(r, 40));
      const urlInput = document.querySelector('[data-cover-custom-url-input="recommendation-42"]');
      urlInput.value = "http://insecure.example.org/cover.jpg";
      urlInput.dispatchEvent(new Event("input", { bubbles: true }));
      await new Promise((r) => setTimeout(r, 20));
      document.querySelector('[data-cover-custom-save-btn="recommendation-42"]').click();
      await new Promise((r) => setTimeout(r, 20));
      const rejectedMessage = document.querySelector('[data-cover-picker-error="recommendation-42"]')?.textContent?.trim() ?? "";

      let previewSrc = "";
      const obs = new MutationObserver(() => {
        const img = document.querySelector('[data-cover-custom-preview="recommendation-42"] img');
        if (img && img.getAttribute("src")) {
          previewSrc = img.getAttribute("src") ?? "";
        }
      });
      obs.observe(document.body, { childList: true, subtree: true, attributes: true });
      urlInput.value = "https://cdn.example.org/piranesi-uk.jpg";
      urlInput.dispatchEvent(new Event("input", { bubbles: true }));
      await new Promise((r) => setTimeout(r, 40));
      obs.disconnect();
      if (!previewSrc) {
        const previewImg = document.querySelector('[data-cover-custom-preview="recommendation-42"] img');
        previewSrc = previewImg ? previewImg.getAttribute("src") ?? "" : "";
      }

      document.querySelector('[data-cover-custom-save-btn="recommendation-42"]').click();
      await new Promise((r) => setTimeout(r, 40));

      // Re-open and reset
      editBtn.click();
      await new Promise((r) => setTimeout(r, 40));
      document.querySelector('[data-cover-reset-btn="recommendation-42"]').click();
      await new Promise((r) => setTimeout(r, 40));

      return {
        nestedButtons,
        detailsToggled,
        searchUrls,
        optionCount,
        rejectedMessage,
        previewSrc,
        savedCovers: window.__savedCovers,
      };
    })()`);

    expect(result.nestedButtons).toBe(0);
    expect(result.detailsToggled).toBe(true);
    expect(result.searchUrls.some((u) => u.startsWith("/api/covers/search?"))).toBe(true);
    expect(result.optionCount).toBe(1);
    expect(result.rejectedMessage.toLowerCase()).toContain("https://");
    expect(result.previewSrc).toBe("https://cdn.example.org/piranesi-uk.jpg");
    expect(result.savedCovers).toEqual([
      "https://covers.openlibrary.org/b/id/5555-L.jpg",
      "https://cdn.example.org/piranesi-uk.jpg",
      null,
    ]);
  });
});
