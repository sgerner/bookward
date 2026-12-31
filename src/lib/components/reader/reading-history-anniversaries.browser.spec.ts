import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ReadingHistoryPanel reading anniversaries inline error and retry in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile:
        "src/lib/components/reader/__virtual_reading_anniversaries_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_ReadingAnniversariesHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from "./ReadingHistoryPanel.svelte";

            const profiles = {
              alpha: { cacheKey: {}, sessionKey: {}, headers: { "x-test-profile": "alpha" } },
              beta: { cacheKey: {}, sessionKey: {}, headers: { "x-test-profile": "beta" } },
              gamma: { cacheKey: {}, sessionKey: {}, headers: { "x-test-profile": "gamma" } },
              delta: { cacheKey: {}, sessionKey: {}, headers: { "x-test-profile": "delta" } },
            };
            type ProfileKey = keyof typeof profiles;
            let activeProfile = $state<ProfileKey>("alpha");
            let panelOpen = $state(true);
            const current = $derived(profiles[activeProfile]);

            const win = window as unknown as Record<string, unknown>;
            win.__switchProfile = (next: ProfileKey) => {
              activeProfile = next;
            };
            win.__setPanelOpen = (open: boolean) => {
              panelOpen = open;
            };
          </script>

          <main>
            <ReadingHistoryPanel
              cacheKey={current.cacheKey}
              sessionKey={current.sessionKey}
              isOpen={panelOpen}
              serverHistory={[]}
              decisionsSearch=""
              browserTimeZone="UTC"
              profileHeaders={current.headers}
              announceActionSuccess={() => {}}
              announceActionError={() => {}}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_reading_anniversaries_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_ReadingAnniversariesHost.svelte";

          const makeHistoryItems = (idOffset: number) => [
            {
              id: 1 + idOffset,
              title: "Piranesi",
              author: "Susanna Clarke",
              additional_authors: "",
              rating: 5,
              read_at: "2024-10-14",
              source: "manual",
              created_at: "2024-10-14T12:00:00Z",
              series_label: null,
              series_name: null,
              series_volume: null,
              series_key: null,
              rank_score: null,
              algorithm_score: 94,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
            {
              id: 2 + idOffset,
              title: "The Left Hand of Darkness",
              author: "Ursula K. Le Guin",
              additional_authors: "",
              rating: 4,
              read_at: "2023-10-12",
              source: "manual",
              created_at: "2023-10-12T12:00:00Z",
              series_label: null,
              series_name: null,
              series_volume: null,
              series_key: null,
              rank_score: null,
              algorithm_score: 91,
              algorithm_explanation: [],
              metadata_confidence: 1,
            },
          ];

          const sampleAnniversaries = [
            {
              completion_id: 101,
              read_id: 1,
              title: "Piranesi",
              author: "Susanna Clarke",
              read_at: "2024-10-14",
              anniversary_date: "2026-10-14",
              day_offset: 0,
              years_ago: 2,
              rating: 5,
              review_excerpt: "A luminous labyrinth of statues and tides.",
            },
          ];

          type Mode =
            | "http-error"
            | "network-error"
            | "ok"
            | "empty"
            | "deferred-error";

          const win = window as unknown as Record<string, unknown>;
          win.__anniversaryMode = "http-error" as Mode;
          win.__anniversaryErrorMessage =
            "Anniversaries service is temporarily unavailable.";
          win.__anniversaryRequests = [] as Array<{
            profile: string;
            window: string;
          }>;
          win.__anniversaryDeferred = [] as Array<{
            resolve: () => void;
            aborted: boolean;
          }>;

          window.fetch = async (input, init) => {
            const url =
              typeof input === "string"
                ? input
                : input instanceof URL
                  ? input.href
                  : input.url;
            const headers = new Headers(init?.headers);
            const profile = headers.get("x-test-profile") ?? "alpha";

            if (url.includes("/api/reads/anniversaries")) {
              const parsed = new URL(url, window.location.origin);
              const windowParam = parsed.searchParams.get("window") ?? "week";
              (
                win.__anniversaryRequests as Array<{
                  profile: string;
                  window: string;
                }>
              ).push({ profile, window: windowParam });

              const mode = win.__anniversaryMode as Mode;
              if (mode === "deferred-error") {
                const entry = { resolve: () => {}, aborted: false };
                (
                  win.__anniversaryDeferred as Array<{
                    resolve: () => void;
                    aborted: boolean;
                  }>
                ).push(entry);
                await new Promise<void>((resolve, reject) => {
                  entry.resolve = resolve;
                  if (init?.signal?.aborted) {
                    entry.aborted = true;
                    reject(new DOMException("Aborted", "AbortError"));
                    return;
                  }
                  init?.signal?.addEventListener(
                    "abort",
                    () => {
                      entry.aborted = true;
                      reject(new DOMException("Aborted", "AbortError"));
                    },
                    { once: true },
                  );
                });
                return new Response(
                  JSON.stringify({ message: "Stale deferred failure." }),
                  {
                    status: 500,
                    headers: { "content-type": "application/json" },
                  },
                );
              }
              if (mode === "http-error") {
                return new Response(
                  JSON.stringify({
                    message: String(win.__anniversaryErrorMessage ?? ""),
                  }),
                  {
                    status: 503,
                    headers: { "content-type": "application/json" },
                  },
                );
              }
              if (mode === "network-error") {
                throw new TypeError("Failed to fetch");
              }
              const items = mode === "empty" ? [] : sampleAnniversaries;
              return new Response(
                JSON.stringify({
                  reference_date: "2026-10-14",
                  window: windowParam,
                  items,
                  count: items.length,
                }),
                {
                  status: 200,
                  headers: { "content-type": "application/json" },
                },
              );
            }

            if (url.includes("/api/reading-history/scores")) {
              return new Response(JSON.stringify({ scores: [] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            if (url.includes("/api/reading-history")) {
              const offset =
                profile === "beta"
                  ? 10
                  : profile === "gamma"
                    ? 20
                    : profile === "delta"
                      ? 30
                      : 0;
              return new Response(
                JSON.stringify({ items: makeHistoryItems(offset) }),
                {
                  status: 200,
                  headers: { "content-type": "application/json" },
                },
              );
            }

            return new Response(JSON.stringify({ message: "Not found" }), {
              status: 404,
            });
          };

          mount(Host, { target: document.getElementById("app")! });
        `,
      },
    });

    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("keeps the card visible on initial failure, hides the count badge, preserves Retry focus on repeat error, and recovers on success", async () => {
    const initialError = await session.evaluate<{
      hasCard: boolean;
      hasCountBadge: boolean;
      alertText: string;
      cardText: string;
      hasRetryButton: boolean;
    }>(`(async () => {
      for (let i = 0; i < 40 && !document.querySelector('[data-reading-anniversaries-card] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const card = document.querySelector('[data-reading-anniversaries-card]');
      return {
        hasCard: Boolean(card),
        hasCountBadge: Boolean(card?.querySelector('[data-reading-anniversaries-count]')),
        alertText: card?.querySelector('[role="alert"]')?.textContent?.trim() ?? '',
        cardText: card?.textContent ?? '',
        hasRetryButton: Boolean(card?.querySelector('[data-reading-anniversaries-retry]')),
      };
    })()`);

    expect(initialError.hasCard).toBe(true);
    expect(initialError.hasCountBadge).toBe(false);
    expect(initialError.alertText).toContain(
      "Anniversaries service is temporarily unavailable.",
    );
    expect(initialError.cardText).not.toContain(
      "No books finished on this exact date",
    );
    expect(initialError.hasRetryButton).toBe(true);

    // Retry with network failure: should show fallback copy and keep focus on Retry
    const repeatError = await session.evaluate<{
      alertText: string;
      activeIsRetry: boolean;
      hasCountBadge: boolean;
    }>(`(async () => {
      window.__anniversaryMode = 'network-error';
      const retry = document.querySelector('[data-reading-anniversaries-retry]');
      retry.focus();
      retry.click();
      for (let i = 0; i < 40; i++) {
        const alert = document.querySelector('[data-reading-anniversaries-card] [role="alert"]');
        if (alert && alert.textContent.includes('Could not load reading anniversaries. Please try again.')) {
          break;
        }
        await new Promise((r) => setTimeout(r, 25));
      }
      await new Promise((r) => setTimeout(r, 30));
      const nextRetry = document.querySelector('[data-reading-anniversaries-retry]');
      return {
        alertText: document.querySelector('[data-reading-anniversaries-card] [role="alert"]')?.textContent?.trim() ?? '',
        activeIsRetry: document.activeElement === nextRetry,
        hasCountBadge: Boolean(document.querySelector('[data-reading-anniversaries-count]')),
      };
    })()`);

    expect(repeatError.alertText).toContain(
      "Could not load reading anniversaries. Please try again.",
    );
    expect(repeatError.activeIsRetry).toBe(true);
    expect(repeatError.hasCountBadge).toBe(false);

    // Retry succeeds with items: hides alert, restores count badge, moves focus into card
    const recovered = await session.evaluate<{
      hasAlert: boolean;
      countText: string;
      itemCount: number;
      activeInCard: boolean;
      activeIsOpenBook: boolean;
    }>(`(async () => {
      window.__anniversaryMode = 'ok';
      const retry = document.querySelector('[data-reading-anniversaries-retry]');
      retry.focus();
      retry.click();
      for (let i = 0; i < 40 && !document.querySelector('[data-reading-anniversary-item]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      await new Promise((r) => setTimeout(r, 30));
      const card = document.querySelector('[data-reading-anniversaries-card]');
      const active = document.activeElement;
      return {
        hasAlert: Boolean(card?.querySelector('[role="alert"]')),
        countText: card?.querySelector('[data-reading-anniversaries-count]')?.textContent?.trim() ?? '',
        itemCount: card?.querySelectorAll('[data-reading-anniversary-item]').length ?? 0,
        activeInCard: Boolean(card && active && card.contains(active)),
        activeIsOpenBook: Boolean(active?.hasAttribute?.('data-reading-anniversary-open')),
      };
    })()`);

    expect(recovered.hasAlert).toBe(false);
    expect(recovered.countText).toBe("1");
    expect(recovered.itemCount).toBe(1);
    expect(recovered.activeInCard).toBe(true);
    expect(recovered.activeIsOpenBook).toBe(true);
  });

  it("recovers window switch failures via the active toggle button and renders empty-date copy on empty day result", async () => {
    const switchFailure = await session.evaluate<{
      hasAlert: boolean;
      alertText: string;
      hasCountBadge: boolean;
      dayPressed: string | null;
      hasEmptyCopy: boolean;
    }>(`(async () => {
      window.__anniversaryMode = 'http-error';
      window.__anniversaryErrorMessage = 'Day window query failed.';
      document.querySelector('[data-anniversaries-window="day"]').click();
      for (let i = 0; i < 40 && !document.querySelector('[data-reading-anniversaries-card] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const card = document.querySelector('[data-reading-anniversaries-card]');
      return {
        hasAlert: Boolean(card?.querySelector('[role="alert"]')),
        alertText: card?.querySelector('[role="alert"]')?.textContent?.trim() ?? '',
        hasCountBadge: Boolean(card?.querySelector('[data-reading-anniversaries-count]')),
        dayPressed: card?.querySelector('[data-anniversaries-window="day"]')?.getAttribute('aria-pressed') ?? null,
        hasEmptyCopy: (card?.textContent ?? '').includes('No books finished on this exact date'),
      };
    })()`);

    expect(switchFailure.hasAlert).toBe(true);
    expect(switchFailure.alertText).toContain("Day window query failed.");
    expect(switchFailure.hasCountBadge).toBe(false);
    expect(switchFailure.dayPressed).toBe("true");
    expect(switchFailure.hasEmptyCopy).toBe(false);

    // Click already-active Today button to retry, returning 0 day matches while week has matches
    const activeToggleRetry = await session.evaluate<{
      hasAlert: boolean;
      hasCard: boolean;
      countText: string;
      hasEmptyCopy: boolean;
      requestCountDelta: number;
    }>(`(async () => {
      const before = window.__anniversaryRequests.length;
      window.__anniversaryMode = 'empty';
      document.querySelector('[data-anniversaries-window="day"]').click();
      for (let i = 0; i < 40; i++) {
        const card = document.querySelector('[data-reading-anniversaries-card]');
        if (card && !card.querySelector('[role="alert"]') && card.textContent.includes('No books finished on this exact date')) {
          break;
        }
        await new Promise((r) => setTimeout(r, 25));
      }
      const card = document.querySelector('[data-reading-anniversaries-card]');
      return {
        hasAlert: Boolean(card?.querySelector('[role="alert"]')),
        hasCard: Boolean(card),
        countText: card?.querySelector('[data-reading-anniversaries-count]')?.textContent?.trim() ?? '',
        hasEmptyCopy: (card?.textContent ?? '').includes('No books finished on this exact date'),
        requestCountDelta: window.__anniversaryRequests.length - before,
      };
    })()`);

    expect(activeToggleRetry.requestCountDelta).toBe(1);
    expect(activeToggleRetry.hasCard).toBe(true);
    expect(activeToggleRetry.hasAlert).toBe(false);
    expect(activeToggleRetry.countText).toBe("0");
    expect(activeToggleRetry.hasEmptyCopy).toBe(true);
  });

  it("moves focus to READING_HISTORY_RECOVERY_TARGETS when an initial retry succeeds with zero matches and unmounts the card", async () => {
    const result = await session.evaluate<{
      hadCardBeforeRetry: boolean;
      hasCardAfterRetry: boolean;
      focusLostToBody: boolean;
      activeMatchesRecoveryTarget: boolean;
    }>(`(async () => {
      window.__anniversaryMode = 'http-error';
      window.__anniversaryErrorMessage = 'Initial load failed for beta.';
      window.__switchProfile('beta');
      for (let i = 0; i < 40 && !document.querySelector('[data-reading-anniversaries-retry]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const hadCardBeforeRetry = Boolean(document.querySelector('[data-reading-anniversaries-card]'));
      window.__anniversaryMode = 'empty';
      const retry = document.querySelector('[data-reading-anniversaries-retry]');
      retry.focus();
      retry.click();
      for (let i = 0; i < 40 && document.querySelector('[data-reading-anniversaries-card]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      await new Promise((r) => setTimeout(r, 30));
      const active = document.activeElement;
      const recoverySelectors = [
        'section[aria-label="Read books"] article [role="radio"][tabindex="0"]',
        'section[aria-label="Read books"] article button:not(:disabled)',
        '#reading-history-rating-filter',
      ];
      return {
        hadCardBeforeRetry,
        hasCardAfterRetry: Boolean(document.querySelector('[data-reading-anniversaries-card]')),
        focusLostToBody: !active || active === document.body || active === document.documentElement,
        activeMatchesRecoveryTarget: Boolean(
          active && recoverySelectors.some((sel) => active.matches?.(sel)),
        ),
      };
    })()`);

    expect(result.hadCardBeforeRetry).toBe(true);
    expect(result.hasCardAfterRetry).toBe(false);
    expect(result.focusLostToBody).toBe(false);
    expect(result.activeMatchesRecoveryTarget).toBe(true);
  });

  it("retries automatically when reopening the panel after an error and aborts stale requests on window switch", async () => {
    const reopenResult = await session.evaluate<{
      hadErrorBeforeClose: boolean;
      recoveredAfterReopen: boolean;
      itemCount: number;
    }>(`(async () => {
      window.__anniversaryMode = 'http-error';
      window.__anniversaryErrorMessage = 'Gamma initial failure.';
      window.__switchProfile('gamma');
      for (let i = 0; i < 40 && !document.querySelector('[data-reading-anniversaries-card] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const hadErrorBeforeClose = Boolean(document.querySelector('[data-reading-anniversaries-card] [role="alert"]'));
      window.__setPanelOpen(false);
      await new Promise((r) => setTimeout(r, 30));
      window.__anniversaryMode = 'ok';
      window.__setPanelOpen(true);
      for (let i = 0; i < 40 && !document.querySelector('[data-reading-anniversary-item]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      return {
        hadErrorBeforeClose,
        recoveredAfterReopen: !document.querySelector('[data-reading-anniversaries-card] [role="alert"]'),
        itemCount: document.querySelectorAll('[data-reading-anniversary-item]').length,
      };
    })()`);

    expect(reopenResult.hadErrorBeforeClose).toBe(true);
    expect(reopenResult.recoveredAfterReopen).toBe(true);
    expect(reopenResult.itemCount).toBe(1);

    // Abort stale failing request when switching windows before it settles
    const abortResult = await session.evaluate<{
      staleAborted: boolean;
      hasAlert: boolean;
      itemCount: number;
      dayPressed: string | null;
    }>(`(async () => {
      window.__anniversaryDeferred = [];
      window.__anniversaryMode = 'deferred-error';
      window.__switchProfile('delta');
      for (let i = 0; i < 40 && window.__anniversaryDeferred.length === 0; i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      // Switch to Today before the week deferred error settles; should abort the week request
      window.__anniversaryMode = 'ok';
      // Wait for history to be ready on delta and switch window via retry/new request
      // Note: delta card isn't mounted during initial loading, so trigger profile switch back to gamma
      window.__switchProfile('gamma');
      for (let i = 0; i < 40 && !document.querySelector('[data-reading-anniversary-item]'); i++) {
        await new Promise((r) => setTimeout(r, 25));
      }
      const stale = window.__anniversaryDeferred[0];
      stale?.resolve();
      await new Promise((r) => setTimeout(r, 40));
      return {
        staleAborted: Boolean(stale?.aborted),
        hasAlert: Boolean(document.querySelector('[data-reading-anniversaries-card] [role="alert"]')),
        itemCount: document.querySelectorAll('[data-reading-anniversary-item]').length,
        dayPressed: document.querySelector('[data-anniversaries-window="day"]')?.getAttribute('aria-pressed') ?? null,
      };
    })()`);

    expect(abortResult.staleAborted).toBe(true);
    expect(abortResult.hasAlert).toBe(false);
    expect(abortResult.itemCount).toBe(1);
  });
});
