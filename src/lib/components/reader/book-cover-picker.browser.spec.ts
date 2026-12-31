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

  it("opens details from the cover, searches alternates, validates custom HTTPS URLs, and resets", async () => {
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

      const editBtn = document.querySelector('[aria-controls="cover-picker-recommendation-42"]');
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

describe("BookCoverPicker inside ModalDialog Escape containment and reopen reset in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_cover_picker_modal_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_CoverPickerModalHost.svelte": `
          <script lang="ts">
            import { flushSync } from "svelte";
            import ModalDialog from "../ModalDialog.svelte";
            import BookCoverPicker from "./BookCoverPicker.svelte";

            let detailsBookId = $state<number | null>(null);
            let openCoverPickerBookId = $state<number | null>(null);
            let coverUrl = $state<string | null>(null);
            let savePending = $state(false);
            let holdNextSave = false;
            let releasePendingSave: (() => void) | null = null;

            function openBookDetails(id: number) {
              detailsBookId = id;
            }

            function closeBookDetails() {
              if (detailsBookId === null) return;
              flushSync(() => {
                detailsBookId = null;
                openCoverPickerBookId = null;
              });
            }

            (window as unknown as Record<string, unknown>).__coverModalHost = {
              openBookDetails,
              closeBookDetails,
              isModalOpen: () => detailsBookId !== null,
              isCoverPickerOpen: () => openCoverPickerBookId === 42,
              holdNextSave: () => {
                holdNextSave = true;
              },
              releaseSave: () => {
                const fn = releasePendingSave;
                releasePendingSave = null;
                fn?.();
              },
            };
          </script>

          <button
            type="button"
            data-open-details-btn
            onclick={() => openBookDetails(42)}
          >
            Open Piranesi details
          </button>

          <ModalDialog
            open={detailsBookId === 42}
            ariaLabel="Book details for Piranesi"
            onClose={closeBookDetails}
          >
            <div data-book-details-content>
              <h2>Piranesi</h2>
              <BookCoverPicker
                itemId={42}
                scope="recommendation"
                bookTitle="Piranesi"
                bookAuthor="Susanna Clarke"
                isbn="9781635575637"
                {coverUrl}
                pending={savePending}
                open={openCoverPickerBookId === 42}
                onOpenChange={(nextOpen) => {
                  openCoverPickerBookId = nextOpen
                    ? 42
                    : openCoverPickerBookId === 42
                      ? null
                      : openCoverPickerBookId;
                }}
                onSave={async (nextCover) => {
                  savePending = true;
                  try {
                    if (holdNextSave) {
                      holdNextSave = false;
                      await new Promise<void>((resolve) => {
                        releasePendingSave = resolve;
                      });
                    }
                    coverUrl = nextCover;
                    return true;
                  } finally {
                    savePending = false;
                  }
                }}
              />
            </div>
          </ModalDialog>
        `,
        "src/lib/components/reader/__virtual_cover_picker_modal_entry.ts": `
          import { mount } from "svelte";
          import CoverPickerModalHost from "./__virtual_CoverPickerModalHost.svelte";

          let searchCount = 0;
          window.fetch = async (url) => {
            if (String(url).startsWith("/api/covers/search?")) {
              searchCount += 1;
            }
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

          (window as unknown as Record<string, unknown>).__getCoverSearchCount = () => searchCount;

          mount(CoverPickerModalHost, { target: document.getElementById("app")! });
        `,
      },
    });
    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  async function waitForExpr(expr: string) {
    const ok = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 80; i++) {
        if (${expr}) return true;
        await new Promise((r) => setTimeout(r, 25));
      }
      return Boolean(${expr});
    })()`);
    expect(ok).toBe(true);
  }

  it("contains Escape when idle or pending, restores trigger focus, and resets cover state on modal reopen", async () => {
    // Open the parent modal
    await session.evaluate(`document.querySelector('[data-open-details-btn]').click()`);
    await waitForExpr(`Boolean(document.querySelector('dialog[open] [data-cover-picker-trigger="recommendation-42"]'))`);

    // 1. Open cover picker via trigger (focus stays on trigger) -> Escape closes picker only
    await session.evaluate(`(() => {
      const trigger = document.querySelector('[data-cover-picker-trigger="recommendation-42"]');
      trigger.focus();
      trigger.click();
    })()`);
    await waitForExpr(`Boolean(document.querySelector('[data-cover-picker-panel="recommendation-42"]'))`);

    await session.pressKey("Escape");
    await waitForExpr(`!document.querySelector('[data-cover-picker-panel="recommendation-42"]')`);

    const afterImmediateEscape = await session.evaluate<{
      modalOpen: boolean;
      activeAttr: string | null;
    }>(`(() => ({
      modalOpen: Boolean(document.querySelector('dialog[open]')),
      activeAttr: document.activeElement?.getAttribute('data-cover-picker-trigger') ?? null,
    }))()`);
    expect(afterImmediateEscape.modalOpen).toBe(true);
    expect(afterImmediateEscape.activeAttr).toBe("recommendation-42");

    // 2. Re-open picker, focus inside panel -> Escape closes picker only and restores focus to trigger
    await session.evaluate(`document.querySelector('[data-cover-picker-trigger="recommendation-42"]').click()`);
    await waitForExpr(`Boolean(document.querySelector('[data-cover-search-input="recommendation-42"]'))`);
    await session.evaluate(`document.querySelector('[data-cover-search-input="recommendation-42"]').focus()`);

    await session.pressKey("Escape");
    await waitForExpr(`!document.querySelector('[data-cover-picker-panel="recommendation-42"]')`);

    const afterInnerEscape = await session.evaluate<{
      modalOpen: boolean;
      activeAttr: string | null;
      activeTag: string;
    }>(`(() => ({
      modalOpen: Boolean(document.querySelector('dialog[open]')),
      activeAttr: document.activeElement?.getAttribute('data-cover-picker-trigger') ?? null,
      activeTag: document.activeElement?.tagName ?? '',
    }))()`);
    expect(afterInnerEscape.modalOpen).toBe(true);
    expect(afterInnerEscape.activeAttr).toBe("recommendation-42");
    expect(afterInnerEscape.activeTag).toBe("BUTTON");

    // 3. With picker closed, Escape still dismisses the parent ModalDialog
    await session.pressKey("Escape");
    await waitForExpr(`!document.querySelector('dialog[open]')`);
    expect(await session.evaluate<boolean>(`window.__coverModalHost.isModalOpen()`)).toBe(false);

    // 4. Re-open modal, open picker, start a pending save:
    //    - controls use aria-disabled/readonly instead of native disabled so focus is not lost
    //    - Escape while pending closes neither the picker nor the modal
    //    - releasing save closes picker and restores trigger focus
    await session.evaluate(`document.querySelector('[data-open-details-btn]').click()`);
    await waitForExpr(`Boolean(document.querySelector('dialog[open] [data-cover-picker-trigger="recommendation-42"]'))`);
    await session.evaluate(`document.querySelector('[data-cover-picker-trigger="recommendation-42"]').click()`);
    await waitForExpr(`Boolean(document.querySelector('[data-cover-custom-url-input="recommendation-42"]'))`);

    await session.evaluate(`(() => {
      window.__coverModalHost.holdNextSave();
      const input = document.querySelector('[data-cover-custom-url-input="recommendation-42"]');
      input.value = "https://cdn.example.org/pending-cover.jpg";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      const saveBtn = document.querySelector('[data-cover-custom-save-btn="recommendation-42"]');
      saveBtn.focus();
      saveBtn.click();
    })()`);
    await waitForExpr(`document.querySelector('[data-cover-custom-save-btn="recommendation-42"]')?.getAttribute('aria-busy') === 'true'`);

    const pendingState = await session.evaluate<{
      saveDisabled: boolean;
      saveAriaDisabled: string | null;
      inputDisabled: boolean;
      inputReadOnly: boolean;
      activeAttr: string | null;
      activeTag: string;
    }>(`(() => {
      const saveBtn = document.querySelector('[data-cover-custom-save-btn="recommendation-42"]');
      const input = document.querySelector('[data-cover-custom-url-input="recommendation-42"]');
      return {
        saveDisabled: Boolean(saveBtn?.hasAttribute('disabled')),
        saveAriaDisabled: saveBtn?.getAttribute('aria-disabled') ?? null,
        inputDisabled: Boolean(input?.hasAttribute('disabled')),
        inputReadOnly: Boolean(input?.readOnly),
        activeAttr: document.activeElement?.getAttribute('data-cover-custom-save-btn') ?? null,
        activeTag: document.activeElement?.tagName ?? '',
      };
    })()`);
    expect(pendingState.saveDisabled).toBe(false);
    expect(pendingState.saveAriaDisabled).toBe("true");
    expect(pendingState.inputDisabled).toBe(false);
    expect(pendingState.inputReadOnly).toBe(true);
    expect(pendingState.activeAttr).toBe("recommendation-42");
    expect(pendingState.activeTag).not.toBe("BODY");

    await session.pressKey("Escape");
    await new Promise((r) => setTimeout(r, 40));

    const whilePendingAfterEscape = await session.evaluate<{
      modalOpen: boolean;
      pickerOpen: boolean;
    }>(`(() => ({
      modalOpen: Boolean(document.querySelector('dialog[open]')),
      pickerOpen: Boolean(document.querySelector('[data-cover-picker-panel="recommendation-42"]')),
    }))()`);
    expect(whilePendingAfterEscape.modalOpen).toBe(true);
    expect(whilePendingAfterEscape.pickerOpen).toBe(true);

    await session.evaluate(`window.__coverModalHost.releaseSave()`);
    await waitForExpr(`!document.querySelector('[data-cover-picker-panel="recommendation-42"]')`);

    const afterSaveRestore = await session.evaluate<{
      modalOpen: boolean;
      activeAttr: string | null;
    }>(`(() => ({
      modalOpen: Boolean(document.querySelector('dialog[open]')),
      activeAttr: document.activeElement?.getAttribute('data-cover-picker-trigger') ?? null,
    }))()`);
    expect(afterSaveRestore.modalOpen).toBe(true);
    expect(afterSaveRestore.activeAttr).toBe("recommendation-42");

    // 5. Open picker, then close modal directly -> reopening modal mounts picker closed without triggering /api/covers/search
    await session.evaluate(`document.querySelector('[data-cover-picker-trigger="recommendation-42"]').click()`);
    await waitForExpr(`Boolean(document.querySelector('[data-cover-picker-panel="recommendation-42"]'))`);
    const searchCountBeforeClose = await session.evaluate<number>(`window.__getCoverSearchCount()`);

    await session.evaluate(`window.__coverModalHost.closeBookDetails()`);
    await waitForExpr(`!document.querySelector('dialog[open]')`);

    await session.evaluate(`document.querySelector('[data-open-details-btn]').click()`);
    await waitForExpr(`Boolean(document.querySelector('dialog[open] [data-cover-picker-trigger="recommendation-42"]'))`);
    await new Promise((r) => setTimeout(r, 50));

    const reopenState = await session.evaluate<{
      pickerOpen: boolean;
      searchCount: number;
    }>(`(() => ({
      pickerOpen: Boolean(document.querySelector('[data-cover-picker-panel="recommendation-42"]')),
      searchCount: window.__getCoverSearchCount(),
    }))()`);
    expect(reopenState.pickerOpen).toBe(false);
    expect(reopenState.searchCount).toBe(searchCountBeforeClose);
  });
});
