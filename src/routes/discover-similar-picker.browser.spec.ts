import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Discover similarity book picker", () => {
  let session: CdpBrowserSession;
  let releaseHistory = () => {};
  const historyRequested = new Promise<void>((resolve) => {
    releaseHistory = resolve;
  });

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
        onRequest: async (req) => {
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
        },
      },
    );
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  const click = (selector: string) =>
    session.evaluate(`document.querySelector('${selector}').click()`);
  const pickerText = () =>
    `document.querySelector("[data-similar-add-picker]")?.textContent`;

  it("loads read books when opened and keeps focus on the strip", async () => {
    await session.evaluate(
      `window.__mountReader({}, "http://bookward.test/?view=discover&similar_to_candidate=101")`,
    );
    await waitForCondition(
      `Boolean(document.querySelector("[data-similar-add-toggle]"))`,
      "add book button",
    );
    await click("[data-similar-add-toggle]");
    await session.evaluate(`(() => {
      const input = document.querySelector("[data-similar-add-input]");
      input.value = "Dune";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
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
});
