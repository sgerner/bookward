import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
  type FetchRequestHandler,
} from "../lib/components/svelte-dom-test-harness";

describe("Discover similarity book picker", () => {
  let session: CdpBrowserSession;
  let activeRequestHandler: FetchRequestHandler = async () => null;

  async function waitForCondition(expression: string, label: string) {
    const ok = await session.evaluate<boolean>(`(async () => {
      const deadline = Date.now() + 5000;
      while (Date.now() < deadline) {
        if (${expression}) return true;
        await new Promise((resolve) => setTimeout(resolve, 20));
      }
      return Boolean(${expression});
    })()`);
    expect(ok, `Timed out waiting for: ${label}`).toBe(true);
  }

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_similar_picker_entry.svelte.ts",
      files: {
        "src/routes/__virtual_similar_picker_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { page, setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";

          (window as unknown as Record<string, unknown>).__enableNetworkFormActions = true;

          const makeBook = (
            id: number,
            title: string,
            genres: string[] = ["Science Fiction"],
            runId = "run-ssr-1",
          ) => ({
            id,
            title,
            author: "Author " + id,
            synopsis: "Synopsis for " + title,
            cover_url: "",
            source_url: "https://books.example/" + id,
            source_id: 7,
            source_name: "Speculative Review",
            source_enabled: true,
            quality_status: "accepted",
            published_on: "2026-04-01",
            published_kind: "published",
            genres,
            series_label: null,
            score: 94,
            metadata_confidence: 0.95,
            explanation: ["High reader affinity"],
            reason: "High reader affinity",
            status: "recommended",
            recommendation_run_id: runId,
          });

          const buildReaderData = (overrides: Record<string, unknown> = {}) => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-discover-err-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-ssr-1",
            books: [
              makeBook(101, "Starter Romance", ["Romance"], "run-ssr-1"),
              makeBook(102, "Starter SciFi", ["Science Fiction"], "run-ssr-1"),
            ],
            recommendations_has_more: false,
            recommendation_genres: ["Mystery", "Romance", "Science Fiction"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            // A fresh Discover load carries no reading history.
            history: [],
            readCount: 1,
            shortlistCount: 0,
            candidateCount: 25,
            acceptedCandidateCount: 25,
            priorDecisionCount: 0,
            preparation: { active: false, scanning: false, scoring: false },
            hydrated: {
              discover: true,
              saved: true,
              decisions: true,
              history: true,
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
            sources: [
              {
                id: 7,
                name: "Speculative Review",
                label: "Speculative Review",
                url: "https://example.org/feed.xml",
                kind: "web",
                lifecycle: "permanent",
                enabled: 1,
                is_default: 0,
                is_custom: 1,
                last_scanned_at: "2026-06-01T10:00:00Z",
                last_status: "ok",
                filters: { include_genres: [], exclude_genres: [] },
              },
            ],
            profile: {
              goodreads_url: "",
              goodreads_rss_last_sync_at: "",
              goodreads_rss_last_status: "",
              goodreads_rss_last_attempt_at: "",
              goodreads_rss_last_error: "",
              default_source_enabled: 1,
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
              digest: {
                enabled: false,
                channels: [],
                day: 1,
                time: "08:00",
                timezone: "UTC",
                minimum_score: 90,
                maximum_books: 5,
                only_new: true,
                app_url: "http://bookward.test",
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
              api_tokens: [],
            },
            initialSourcesView: null,
            initialSettingsView: null,
            ...overrides,
          });

          const liveData = $state({ value: buildReaderData() });
          let activeMount: Record<string, unknown> | null = null;

          function mountReader(
            overrides: Record<string, unknown> = {},
            mountUrl = "http://bookward.test/?view=discover",
          ) {
            const target = document.getElementById("app")!;
            if (activeMount) {
              unmount(activeMount);
              activeMount = null;
            }
            target.innerHTML = "";
            liveData.value = buildReaderData(overrides);
            window.history.replaceState({}, "", mountUrl);
            setHarnessPage({
              url: new URL(mountUrl),
              status: 200,
              error: null,
              form: null,
            });
            activeMount = mount(ReaderPage, {
              target,
              props: {
                get data() {
                  return liveData.value;
                },
                get form() {
                  return page.form;
                },
              },
            });
            flushSync();
          }

          Object.assign(window, {
            __flush: flushSync,
            __mountReader: mountReader,
          });
        `,
      },
    });

    bundle.css += `
      .flex { display: flex; }
      .sr-only {
        position: absolute;
        width: 1px;
        height: 1px;
        padding: 0;
        margin: -1px;
        overflow: hidden;
        clip: rect(0, 0, 0, 0);
        white-space: nowrap;
        border-width: 0;
      }
    `;
    session = await CdpBrowserSession.launch(
      { width: 1280, height: 900 },
      {
        onRequest: async (req) => activeRequestHandler(req),
      },
    );
    await session.loadBundle(bundle);
  }, 45_000);

  beforeEach(() => {
    activeRequestHandler = async (req) => {
      if (req.url.pathname === "/api/reading-history") {
        return {
          status: 200,
          body: JSON.stringify({ items: [] }),
        };
      }
      if (req.url.pathname === "/api/recommendations") {
        return {
          status: 200,
          body: JSON.stringify({ items: [], has_more: false }),
        };
      }
      return null;
    };
  });

  afterAll(async () => {
    await session?.close();
  });

  const click = (selector: string) =>
    session.evaluate(`document.querySelector('${selector}').click()`);
  const setSearchInput = (value: string) =>
    session.evaluate(`(() => {
      const input = document.querySelector("[data-similar-add-input]");
      input.value = ${JSON.stringify(value)};
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
  const pickerText = () =>
    `document.querySelector("[data-similar-add-picker]")?.textContent`;

  it("loads read books when opened and keeps focus on the strip", async () => {
    let releaseHistory = () => {};
    const historyRequested = new Promise<void>((resolve) => {
      releaseHistory = resolve;
    });
    activeRequestHandler = async (req) => {
      if (req.url.pathname === "/api/reading-history") {
        await historyRequested;
        return {
          status: 200,
          body: JSON.stringify({
            items: [
              { id: 11, title: "Dune", author: "Frank Herbert" },
              { id: 12, title: "Dune Anthology", author: "" },
            ],
          }),
        };
      }
      if (req.url.pathname !== "/api/recommendations") return null;
      return {
        status: 200,
        body: JSON.stringify({ items: [], has_more: false }),
      };
    };

    await session.evaluate(
      `window.__mountReader({}, "http://bookward.test/?view=discover&similar_to_candidate=101")`,
    );
    await waitForCondition(
      `Boolean(document.querySelector("[data-similar-add-toggle]"))`,
      "add book button",
    );
    await click("[data-similar-add-toggle]");
    await setSearchInput("Dune");
    await waitForCondition(
      `${pickerText()}?.includes("Loading your reading history")`,
      "history loading state",
    );
    expect(await session.evaluate(pickerText())).not.toContain(
      "No matching books",
    );

    releaseHistory();
    await waitForCondition(
      `Boolean(document.querySelector('[data-similar-add-option="read:11"]')) && Boolean(document.querySelector('[data-similar-add-option="read:12"]'))`,
      "read book suggestions",
    );

    const optionAriaCheck = await session.evaluate<{
      withAuthorAriaLabel: string | null;
      withAuthorSeparatorHidden: boolean;
      withoutAuthorAriaLabel: string | null;
      withoutAuthorHasSeparator: boolean;
    }>(`(() => {
      const withAuthor = document.querySelector('[data-similar-add-option="read:11"]');
      const withoutAuthor = document.querySelector('[data-similar-add-option="read:12"]');
      const sep = withAuthor?.querySelector('span[aria-hidden="true"]');
      return {
        withAuthorAriaLabel: withAuthor?.getAttribute("aria-label") ?? null,
        withAuthorSeparatorHidden: Boolean(sep && sep.textContent?.includes("·")),
        withoutAuthorAriaLabel: withoutAuthor?.getAttribute("aria-label") ?? null,
        withoutAuthorHasSeparator: Boolean(withoutAuthor?.querySelector('span[aria-hidden="true"]')),
      };
    })()`);
    expect(optionAriaCheck).toEqual({
      withAuthorAriaLabel: null,
      withAuthorSeparatorHidden: true,
      withoutAuthorAriaLabel: null,
      withoutAuthorHasSeparator: false,
    });

    const positiveWithAuthorAx = await session.getAxSummary('[data-similar-add-option="read:11"]');
    expect(positiveWithAuthorAx.role).toBe("button");
    expect(positiveWithAuthorAx.name).toBe("Dune Frank Herbert Read (Add as Like seed)");

    const positiveWithoutAuthorAx = await session.getAxSummary('[data-similar-add-option="read:12"]');
    expect(positiveWithoutAuthorAx.role).toBe("button");
    expect(positiveWithoutAuthorAx.name).toBe("Dune Anthology Read (Add as Like seed)");

    await click('[data-similar-add-mode="negative"]');
    await session.evaluate(`window.__flush()`);
    expect((await session.getAxSummary('[data-similar-add-option="read:11"]')).name).toBe(
      "Dune Frank Herbert Read (Add as Less like seed)",
    );
    expect((await session.getAxSummary('[data-similar-add-option="read:12"]')).name).toBe(
      "Dune Anthology Read (Add as Less like seed)",
    );

    await click('[data-similar-add-mode="positive"]');
    await session.evaluate(`window.__flush()`);

    await click('[data-similar-add-option="read:11"]');
    await waitForCondition(
      `Boolean(document.querySelector('[data-similar-entity="read:11"]'))`,
      "read seed chip",
    );
    await waitForCondition(
      `document.activeElement?.matches("[data-similar-add-toggle]")`,
      "focus after adding",
    );

    await click('[data-similar-entity="read:11"] [data-remove-similar-chip]');
    await waitForCondition(
      `!document.querySelector('[data-similar-entity="read:11"]')`,
      "read seed removed",
    );
    await waitForCondition(
      `document.activeElement?.matches("[data-similar-add-toggle]")`,
      "focus after removing",
    );
  }, 30_000);

  it("surfaces remote catalog HTTP failures without empty-match copy and retries inline", async () => {
    let searchAttempts = 0;
    let releaseRetry = () => {};
    const retryGate = new Promise<void>((resolve) => {
      releaseRetry = resolve;
    });

    activeRequestHandler = async (req) => {
      if (req.url.pathname === "/api/reading-history") {
        return { status: 200, body: JSON.stringify({ items: [] }) };
      }
      if (
        req.url.pathname === "/api/recommendations" &&
        req.url.searchParams.get("search") === "Hyperion"
      ) {
        searchAttempts += 1;
        if (searchAttempts === 1) {
          return {
            status: 500,
            body: JSON.stringify({ detail: "Catalog unavailable" }),
          };
        }
        await retryGate;
        return {
          status: 200,
          body: JSON.stringify({
            items: [{ id: 201, title: "Hyperion", author: "Dan Simmons" }],
            has_more: false,
          }),
        };
      }
      if (req.url.pathname === "/api/recommendations") {
        return {
          status: 200,
          body: JSON.stringify({ items: [], has_more: false }),
        };
      }
      return null;
    };

    await session.evaluate(
      `window.__mountReader({}, "http://bookward.test/?view=discover&similar_to_candidate=101")`,
    );
    await waitForCondition(
      `Boolean(document.querySelector("[data-similar-add-toggle]"))`,
      "add book button",
    );
    await click("[data-similar-add-toggle]");
    await setSearchInput("Hyperion");

    await waitForCondition(
      `Boolean(document.querySelector("[data-similar-add-remote-error] [role='alert']"))`,
      "remote search error alert",
    );
    expect(await session.evaluate(pickerText())).not.toContain(
      "No matching books found.",
    );

    const retryAx = await session.getAxSummary("[data-similar-add-remote-retry]");
    expect(retryAx.role).toBe("button");
    expect(retryAx.name).toBe("Retry search");

    await session.evaluate(`(() => {
      const btn = document.querySelector("[data-similar-add-remote-retry]");
      btn.focus();
      btn.click();
    })()`);

    await waitForCondition(
      `document.querySelector("[data-similar-add-remote-retry]")?.getAttribute("aria-busy") === "true" && document.querySelector("[data-similar-add-remote-retry]")?.getAttribute("aria-disabled") === "true"`,
      "remote retry busy state",
    );

    releaseRetry();

    await waitForCondition(
      `Boolean(document.querySelector('[data-similar-add-option="candidate:201"]')) && !document.querySelector("[data-similar-add-remote-error]")`,
      "remote retry recovered suggestion",
    );
    await waitForCondition(
      `document.activeElement?.matches("[data-similar-add-input]")`,
      "focus returned to picker input after remote retry",
    );
  }, 30_000);

  it("surfaces remote catalog network failures alongside local matches and clears stale remote results", async () => {
    let starterAttempts = 0;

    activeRequestHandler = async (req) => {
      if (req.url.pathname === "/api/reading-history") {
        return { status: 200, body: JSON.stringify({ items: [] }) };
      }
      if (req.url.pathname === "/api/recommendations") {
        const search = req.url.searchParams.get("search");
        if (search === "Star") {
          return {
            status: 200,
            body: JSON.stringify({
              items: [{ id: 301, title: "Starter Remote Stale", author: "Stale Author" }],
              has_more: false,
            }),
          };
        }
        if (search === "Starter") {
          starterAttempts += 1;
          if (starterAttempts === 1) {
            return { errorReason: "Failed" };
          }
          return {
            status: 200,
            body: JSON.stringify({
              items: [{ id: 302, title: "Starter Remote Fresh", author: "Fresh Author" }],
              has_more: false,
            }),
          };
        }
        return {
          status: 200,
          body: JSON.stringify({ items: [], has_more: false }),
        };
      }
      return null;
    };

    await session.evaluate(
      `window.__mountReader({}, "http://bookward.test/?view=discover&similar_to_candidate=101")`,
    );
    await waitForCondition(
      `Boolean(document.querySelector("[data-similar-add-toggle]"))`,
      "add book button",
    );
    await click("[data-similar-add-toggle]");
    await setSearchInput("Star");
    await waitForCondition(
      `Boolean(document.querySelector('[data-similar-add-option="candidate:301"]'))`,
      "initial remote catalog result",
    );

    await setSearchInput("Starter");
    await waitForCondition(
      `Boolean(document.querySelector("[data-similar-add-remote-error] [role='alert']"))`,
      "remote network failure alert with local match",
    );
    const stateOnFailure = await session.evaluate<{
      hasLocalMatch: boolean;
      hasStaleRemote: boolean;
      hasRetryButton: boolean;
    }>(`({
      hasLocalMatch: Boolean(document.querySelector('[data-similar-add-option="candidate:102"]')),
      hasStaleRemote: Boolean(document.querySelector('[data-similar-add-option="candidate:301"]')),
      hasRetryButton: Boolean(document.querySelector("[data-similar-add-remote-retry]")),
    })`);
    expect(stateOnFailure).toEqual({
      hasLocalMatch: true,
      hasStaleRemote: false,
      hasRetryButton: true,
    });

    await session.evaluate(`(() => {
      const btn = document.querySelector("[data-similar-add-remote-retry]");
      btn.focus();
      btn.click();
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-similar-add-option="candidate:302"]')) && !document.querySelector("[data-similar-add-remote-error]")`,
      "recovered remote catalog result alongside local match",
    );
    await waitForCondition(
      `document.activeElement?.matches("[data-similar-add-input]")`,
      "focus restored to picker input",
    );
  }, 30_000);

  it("shows distinct retry controls for history and remote errors and retries history inline", async () => {
    let historyAttempts = 0;
    let releaseHistoryRetry = () => {};
    const historyRetryGate = new Promise<void>((resolve) => {
      releaseHistoryRetry = resolve;
    });

    activeRequestHandler = async (req) => {
      if (req.url.pathname === "/api/reading-history") {
        historyAttempts += 1;
        if (historyAttempts === 1) {
          return {
            status: 500,
            body: JSON.stringify({ detail: "History unavailable" }),
          };
        }
        await historyRetryGate;
        return {
          status: 200,
          body: JSON.stringify({
            items: [{ id: 41, title: "Neuromancer", author: "William Gibson" }],
          }),
        };
      }
      if (
        req.url.pathname === "/api/recommendations" &&
        req.url.searchParams.get("search") === "Neuromancer"
      ) {
        return {
          status: 503,
          body: JSON.stringify({ detail: "Catalog unavailable" }),
        };
      }
      if (req.url.pathname === "/api/recommendations") {
        return {
          status: 200,
          body: JSON.stringify({ items: [], has_more: false }),
        };
      }
      return null;
    };

    await session.evaluate(
      `window.__mountReader({}, "http://bookward.test/?view=discover&similar_to_candidate=101")`,
    );
    await waitForCondition(
      `Boolean(document.querySelector("[data-similar-add-toggle]"))`,
      "add book button",
    );
    await click("[data-similar-add-toggle]");
    await waitForCondition(
      `Boolean(document.querySelector("[data-similar-add-history-error] [role='alert']"))`,
      "history error alert",
    );

    await setSearchInput("Neuromancer");
    await waitForCondition(
      `Boolean(document.querySelector("[data-similar-add-remote-error] [role='alert']"))`,
      "remote error alert alongside history error",
    );

    const remoteRetryAx = await session.getAxSummary("[data-similar-add-remote-retry]");
    const historyRetryAx = await session.getAxSummary("[data-similar-add-history-retry]");
    expect(remoteRetryAx.name).toBe("Retry search");
    expect(historyRetryAx.name).toBe("Retry history");

    await session.evaluate(`(() => {
      const btn = document.querySelector("[data-similar-add-history-retry]");
      btn.focus();
      btn.click();
    })()`);

    await waitForCondition(
      `document.querySelector("[data-similar-add-history-retry]")?.getAttribute("aria-busy") === "true" && Boolean(document.querySelector("[data-similar-add-picker]"))`,
      "history retry busy while picker stays open",
    );

    releaseHistoryRetry();

    await waitForCondition(
      `Boolean(document.querySelector('[data-similar-add-option="read:41"]')) && !document.querySelector("[data-similar-add-history-error]")`,
      "history retry recovered read suggestion",
    );
    await waitForCondition(
      `document.activeElement?.matches("[data-similar-add-input]")`,
      "focus returned to picker input after history retry",
    );
  }, 30_000);

  it("ignores aborted remote search failures on query clear and picker close", async () => {
    let releaseFirstSearch = () => {};
    const firstSearchGate = new Promise<void>((resolve) => {
      releaseFirstSearch = resolve;
    });
    let sawFirstSearch = false;

    activeRequestHandler = async (req) => {
      if (req.url.pathname === "/api/reading-history") {
        return { status: 200, body: JSON.stringify({ items: [] }) };
      }
      if (
        req.url.pathname === "/api/recommendations" &&
        req.url.searchParams.get("search") === "Solaris"
      ) {
        sawFirstSearch = true;
        await firstSearchGate;
        return {
          status: 500,
          body: JSON.stringify({ detail: "Late failure" }),
        };
      }
      if (req.url.pathname === "/api/recommendations") {
        return {
          status: 200,
          body: JSON.stringify({ items: [], has_more: false }),
        };
      }
      return null;
    };

    await session.evaluate(
      `window.__mountReader({}, "http://bookward.test/?view=discover&similar_to_candidate=101")`,
    );
    await waitForCondition(
      `Boolean(document.querySelector("[data-similar-add-toggle]"))`,
      "add book button",
    );
    await click("[data-similar-add-toggle]");
    await setSearchInput("Solaris");

    // Wait until the debounced remote search request is actually in flight.
    const deadline = Date.now() + 3000;
    while (!sawFirstSearch && Date.now() < deadline) {
      await new Promise((resolve) => setTimeout(resolve, 20));
    }
    expect(sawFirstSearch).toBe(true);

    // Clearing the query below 2 characters aborts the in-flight request.
    await setSearchInput("S");
    releaseFirstSearch();
    await new Promise((resolve) => setTimeout(resolve, 250));

    expect(
      await session.evaluate(
        `Boolean(document.querySelector("[data-similar-add-remote-error]"))`,
      ),
    ).toBe(false);

    // Trigger a failure, then close and reopen the picker to verify error state resets.
    let failSecond = true;
    activeRequestHandler = async (req) => {
      if (req.url.pathname === "/api/reading-history") {
        return { status: 200, body: JSON.stringify({ items: [] }) };
      }
      if (
        req.url.pathname === "/api/recommendations" &&
        req.url.searchParams.get("search") === "Foundation"
      ) {
        if (failSecond) {
          return { status: 500, body: JSON.stringify({ detail: "Boom" }) };
        }
      }
      if (req.url.pathname === "/api/recommendations") {
        return {
          status: 200,
          body: JSON.stringify({ items: [], has_more: false }),
        };
      }
      return null;
    };

    await setSearchInput("Foundation");
    await waitForCondition(
      `Boolean(document.querySelector("[data-similar-add-remote-error]"))`,
      "remote error before close",
    );

    failSecond = false;
    await click('button[aria-label="Close add similarity book picker"]');
    await waitForCondition(
      `!document.querySelector("[data-similar-add-picker]")`,
      "picker closed",
    );
    await click("[data-similar-add-toggle]");
    await waitForCondition(
      `Boolean(document.querySelector("[data-similar-add-picker]"))`,
      "picker reopened",
    );
    expect(
      await session.evaluate(
        `Boolean(document.querySelector("[data-similar-add-remote-error]"))`,
      ),
    ).toBe(false);
  }, 30_000);
});
