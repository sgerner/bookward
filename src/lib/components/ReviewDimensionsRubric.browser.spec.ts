import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "./svelte-dom-test-harness";

describe("Four-dimension review rubric in MarkReadModal and BookReviewDimensionsControls", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/__review_dimensions_browser_entry.ts",
      includeTailwindAndLayoutCss: true,
      files: {
        "src/lib/components/__ReviewDimensionsHarness.svelte": `
          <script lang="ts">
            import MarkReadModal from "#lib/components/reader/MarkReadModal.svelte";
            import BookReviewDimensionsControls from "#lib/components/reader/BookReviewDimensionsControls.svelte";
            import type { PageBook } from "#lib/components/reader/types.js";
            import type { ReviewDimensions } from "#lib/review-dimensions.js";

            let activeBook = $state<PageBook | null>({
              id: 42,
              title: "Piranesi",
              author: "Susanna Clarke",
              description: "A labyrinth of endless halls.",
              cover_url: "",
              source_url: "",
              source_id: 1,
              source_name: "Demo",
              release_date: null,
              date_kind: "unknown",
              genres: ["Fantasy"],
              score: 92,
              explanation: [],
              status: "saved",
            } as unknown as PageBook);

            let historyDimensions = $state<ReviewDimensions>({
              plot: 4.5,
              atmosphere: 5,
            });
            let historyOverallRating = $state<number | null>(4.75);
            let savedCalls = $state<ReviewDimensions[]>([]);

            async function handleHistorySave(input: { review_dimensions: ReviewDimensions }) {
              savedCalls = [...savedCalls, input.review_dimensions];
              historyDimensions = { ...input.review_dimensions };
              return true;
            }

            (window as unknown as Record<string, unknown>).__rubricTest = {
              closeModal: () => {
                activeBook = null;
              },
              openModal: () => {
                activeBook = {
                  id: 42,
                  title: "Piranesi",
                  author: "Susanna Clarke",
                  description: "A labyrinth of endless halls.",
                  cover_url: "",
                  source_url: "",
                  source_id: 1,
                  source_name: "Demo",
                  release_date: null,
                  date_kind: "unknown",
                  genres: ["Fantasy"],
                  score: 92,
                  explanation: [],
                  status: "saved",
                } as unknown as PageBook;
              },
              getSavedCalls: () => JSON.parse(JSON.stringify(savedCalls)),
              getHistoryOverallRating: () => historyOverallRating,
            };
          </script>

          <div class="p-6 bg-surface-50-950 text-surface-950-50 min-h-screen">
            <section class="max-w-xl rounded-2xl border border-surface-300-700/60 p-4">
              <h2 class="text-base font-semibold">Piranesi</h2>
              <p class="text-xs text-surface-600-400">Overall rating: {historyOverallRating}★</p>
              <div class="mt-3">
                <BookReviewDimensionsControls
                  itemId={101}
                  bookTitle="Piranesi"
                  reviewDimensions={historyDimensions}
                  onSave={handleHistorySave}
                />
              </div>
            </section>

            <MarkReadModal
              book={activeBook}
              isPending={() => false}
              motionDuration={() => 0}
              onClose={() => (activeBook = null)}
            />
          </div>
        `,
        "src/lib/components/__review_dimensions_browser_entry.ts": `
          import { mount } from "svelte";
          import Harness from "./__ReviewDimensionsHarness.svelte";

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

  it("keeps MarkReadModal rubric collapsed by default and submits dimension scores independently of overall rating", async () => {
    const initialState = await session.evaluate<{
      expanded: string | null;
      panelPresent: boolean;
      hiddenDimensions: string | null;
      hiddenRating: string | null;
    }>(`(() => {
      const toggle = document.querySelector('[data-mark-read-rubric-toggle]');
      const panel = document.querySelector('[data-mark-read-rubric-panel]');
      const hiddenDim = document.querySelector('input[name="review_dimensions"]');
      const hiddenRating = document.querySelector('input[name="rating"]');
      return {
        expanded: toggle?.getAttribute('aria-expanded') ?? null,
        panelPresent: Boolean(panel),
        hiddenDimensions: hiddenDim?.value ?? null,
        hiddenRating: hiddenRating?.value ?? null,
      };
    })()`);

    expect(initialState.expanded).toBe("false");
    expect(initialState.panelPresent).toBe(false);
    expect(initialState.hiddenDimensions).toBe("");
    expect(initialState.hiddenRating).toBe("");

    // Expand rubric and score Plot = 4.25 and Atmosphere = 5 without setting overall rating
    const afterScoring = await session.evaluate<{
      expanded: string | null;
      panelPresent: boolean;
      toggleText: string;
      hiddenDimensions: string;
      hiddenRating: string;
    }>(`(async () => {
      const toggle = document.querySelector('[data-mark-read-rubric-toggle]');
      toggle.click();
      await new Promise((r) => setTimeout(r, 30));

      const plotSelect = document.querySelector('[data-rating-select="mark-read-dim-plot"]');
      plotSelect.value = '4.25';
      plotSelect.dispatchEvent(new Event('change', { bubbles: true }));

      const atmosphereStar5 = document.querySelector('[data-rating-star="mark-read-dim-atmosphere-5"]');
      atmosphereStar5.click();
      await new Promise((r) => setTimeout(r, 30));

      const hiddenDim = document.querySelector('input[name="review_dimensions"]');
      const hiddenRating = document.querySelector('input[name="rating"]');
      return {
        expanded: toggle.getAttribute('aria-expanded'),
        panelPresent: Boolean(document.querySelector('[data-mark-read-rubric-panel]')),
        toggleText: toggle.textContent?.trim() ?? '',
        hiddenDimensions: hiddenDim.value,
        hiddenRating: hiddenRating.value,
      };
    })()`);

    expect(afterScoring.expanded).toBe("true");
    expect(afterScoring.panelPresent).toBe(true);
    expect(afterScoring.toggleText).toContain("2 of 4 scored");
    expect(JSON.parse(afterScoring.hiddenDimensions)).toEqual({
      plot: 4.25,
      atmosphere: 5,
    });
    expect(afterScoring.hiddenRating).toBe("");
  });

  it("displays saved dimension badges on Reading History cards and edits/clears dimensions inline without changing overall rating", async () => {
    // Close modal so history card controls are unobstructed
    const result = await session.evaluate<{
      initialBadges: string[];
      afterEditBadges: string[];
      afterClearBadges: string[];
      savedCalls: Array<Record<string, number>>;
      overallRating: number | null;
    }>(`(async () => {
      window.__rubricTest.closeModal();
      await new Promise((r) => setTimeout(r, 30));

      const readBadges = () =>
        Array.from(document.querySelectorAll('[data-review-dimension-badge]')).map(
          (el) => el.textContent?.replace(/\\s+/g, ' ').trim() ?? ''
        );

      const initialBadges = readBadges();

      // Open inline editor
      const toggle = document.querySelector('[data-review-dimensions-toggle="history-101"]');
      toggle.click();
      await new Promise((r) => setTimeout(r, 30));

      // Add Writing = 4.75 and clear Plot
      const writingSelect = document.querySelector('[data-rating-select="history-101-dim-writing"]');
      writingSelect.value = '4.75';
      writingSelect.dispatchEvent(new Event('change', { bubbles: true }));

      const plotClear = document.querySelector('[data-rating-clear="history-101-dim-plot"]');
      plotClear.click();
      await new Promise((r) => setTimeout(r, 30));

      // Save breakdown
      const saveBtn = document.querySelector('[data-review-dimensions-save="history-101"]');
      saveBtn.click();
      await new Promise((r) => setTimeout(r, 40));
      const afterEditBadges = readBadges();

      // Re-open and clear all
      document.querySelector('[data-review-dimensions-toggle="history-101"]').click();
      await new Promise((r) => setTimeout(r, 30));
      document.querySelector('[data-review-dimensions-clear="history-101"]').click();
      await new Promise((r) => setTimeout(r, 40));
      const afterClearBadges = readBadges();

      return {
        initialBadges,
        afterEditBadges,
        afterClearBadges,
        savedCalls: window.__rubricTest.getSavedCalls(),
        overallRating: window.__rubricTest.getHistoryOverallRating(),
      };
    })()`);

    expect(result.initialBadges).toEqual(["Plot: 4.5★", "Atmosphere: 5★"]);
    expect(result.afterEditBadges).toEqual(["Writing: 4.75★", "Atmosphere: 5★"]);
    expect(result.afterClearBadges).toEqual([]);
    expect(result.savedCalls).toEqual([
      { writing: 4.75, atmosphere: 5 },
      {},
    ]);
    expect(result.overallRating).toBe(4.75);
  });
});
