import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Discover Followed authors reloads cleanly on followed_authors workspace deltas", () => {
  let session: CdpBrowserSession;
  const recommendationsRequests: string[] = [];
  const unfollowRequests: Array<{ key: string; name: string }> = [];
  const followRequests: Array<{ author: string }> = [];
  const muteRequests: Array<{ author: string }> = [];

  type AuthorEntry = { key: string; name: string };
  type MutedAuthorEntry = AuthorEntry & {
    mode?: "hide" | "label";
    label_text?: string;
  };
  let followedAuthorsState: AuthorEntry[] = [];
  let mutedAuthorsState: MutedAuthorEntry[] = [];
  let deferFollowResponse: (() => void) | null = null;
  let shouldDeferFollow = false;
  function releaseDeferredFollow() {
    const release = deferFollowResponse;
    deferFollowResponse = null;
    release?.();
  }
  let catalogPool: Array<ReturnType<typeof makeBook>> = [];
  let pageSize = 2;

  const normalizeAuthorKey = (author: string) =>
    author
      .split(/\s*(?:;|\/|\band\b|&|\+)\s*/i)[0]
      ?.trim()
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/[^a-z0-9\s]/g, " ")
      .replace(/\s+/g, " ")
      .trim() ?? "";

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

  const makeBook = (
    id: number,
    title: string,
    author: string,
    opts: {
      genres?: string[];
      score?: number;
      status?: string;
      runId?: string;
    } = {},
  ) => ({
    id,
    title,
    author,
    synopsis: `Synopsis for ${title}`,
    cover_url: "",
    source_url: `https://books.example/${id}`,
    source_id: 7,
    source_name: "Speculative Review",
    source_enabled: true,
    quality_status: "accepted",
    published_on: "2026-04-01",
    published_kind: "published",
    genres: opts.genres ?? ["Science Fiction"],
    series_label: null,
    score: opts.score ?? 94,
    metadata_confidence: 0.95,
    explanation: ["High reader affinity"],
    reason: "High reader affinity",
    status: opts.status ?? "recommended",
    recommendation_run_id:
      (opts.status ?? "recommended") === "recommended"
        ? (opts.runId ?? "run-ssr-1")
        : "",
  });

  async function selectFollowedAuthorsFilter() {
    const selected = await session.evaluate<boolean>(`(() => {
      const selects = Array.from(document.querySelectorAll('select'));
      const authorSelect = selects.find((el) =>
        Array.from(el.options).some((opt) => opt.value === 'followed_authors'),
      );
      if (!authorSelect) return false;
      authorSelect.value = 'followed_authors';
      authorSelect.dispatchEvent(new Event('change', { bubbles: true }));
      return true;
    })()`);
    expect(selected, "Expected Author familiarity select with followed_authors option").toBe(
      true,
    );
  }

  async function clickCardMenuAction(
    bookTitle: string,
    action: "unfollow-author" | "follow-author" | "mute-author",
  ) {
    const opened = await session.evaluate<boolean>(`(() => {
      const cards = Array.from(document.querySelectorAll('[data-book-card]'));
      const card = cards.find((el) => el.textContent?.includes(${JSON.stringify(bookTitle)}));
      if (!card) return false;
      const trigger = card.querySelector('button[aria-haspopup="dialog"]');
      if (!(trigger instanceof HTMLElement)) return false;
      trigger.click();
      return true;
    })()`);
    expect(opened, `Expected card menu trigger for ${bookTitle}`).toBe(true);

    await waitForCondition(
      `Boolean(document.querySelector('button[data-card-action=${JSON.stringify(action)}]'))`,
      `${action} button visible for ${bookTitle}`,
    );

    const clicked = await session.evaluate<boolean>(`(() => {
      const btn = document.querySelector('button[data-card-action=${JSON.stringify(action)}]');
      if (!(btn instanceof HTMLElement)) return false;
      btn.click();
      return true;
    })()`);
    expect(clicked, `Expected to click ${action} for ${bookTitle}`).toBe(true);
  }

  async function clickUndoButton() {
    await waitForCondition(
      `Boolean(document.querySelector('button[data-undo-button]'))`,
      "Undo button visible in notification banner",
    );
    const clicked = await session.evaluate<boolean>(`(() => {
      const btn = document.querySelector('button[data-undo-button]');
      if (!(btn instanceof HTMLElement)) return false;
      btn.click();
      return true;
    })()`);
    expect(clicked, "Expected to click Undo button").toBe(true);
  }

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile:
        "src/routes/__virtual_discover_followed_authors_reconcile_entry.svelte.ts",
      files: {
        "src/routes/__virtual_discover_followed_authors_reconcile_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { page, setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";

          (window as unknown as Record<string, unknown>).__enableNetworkFormActions = true;

          const buildProfile = (profileOverrides: Record<string, unknown> = {}) => ({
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
            muted_authors: [],
            followed_authors: [],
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
            ...profileOverrides,
          });

          const buildReaderData = (overrides: Record<string, unknown> = {}) => {
            const { profile: profileOverrides, ...restOverrides } = overrides as {
              profile?: Record<string, unknown>;
            };
            return {
              user: {
                id: 1,
                username: "reader",
                display_name: "Reader",
                role: "admin",
                profile_id: "profile-discover-followed-1",
                must_change_password: false,
                auth_methods: ["password"],
              },
              restoreFenced: false,
              restoreFenceDetail: "",
              recommendation_run_id: "run-ssr-1",
              books: [],
              recommendations_has_more: false,
              recommendation_genres: ["Fantasy", "Science Fiction"],
              decisions: [],
              decisions_has_more: false,
              decision_genres: [],
              history: [
                { id: 11, title: "Dune", author: "Frank Herbert", rating: 5, read_at: "2026-01-15" },
              ],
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
              profile: buildProfile(profileOverrides),
              initialSourcesView: null,
              initialSettingsView: null,
              ...restOverrides,
            };
          };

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

    session = await CdpBrowserSession.launch(
      { width: 1280, height: 900 },
      {
        onRequest: async (req) => {
          if (req.method === "POST" && req.url.search.includes("/unfollowAuthor")) {
            const keyMatch = req.postData?.match(/name="key"\r?\n\r?\n([^\r\n]+)/);
            const nameMatch = req.postData?.match(/name="name"\r?\n\r?\n([^\r\n]+)/);
            const key = keyMatch?.[1]?.trim() ?? "";
            const name = nameMatch?.[1]?.trim() ?? key;
            unfollowRequests.push({ key, name });

            const removedEntry = followedAuthorsState.find(
              (entry) => entry.key === key,
            );
            followedAuthorsState = followedAuthorsState.filter(
              (entry) => entry.key !== key,
            );

            return {
              status: 200,
              body: JSON.stringify({
                type: "success",
                status: 200,
                data: removedEntry
                  ? {
                      message: `Unfollowed ${removedEntry.name}.`,
                      undo_followed_author: {
                        key: removedEntry.key,
                        name: removedEntry.name,
                        action: "unfollow",
                      },
                      undo_label: `unfollowing ${removedEntry.name}`,
                      delta: {
                        profile: {
                          followed_authors: followedAuthorsState,
                        },
                      },
                    }
                  : {
                      message: `${name} was not followed.`,
                      delta: {
                        profile: {
                          followed_authors: followedAuthorsState,
                        },
                      },
                    },
              }),
            };
          }

          if (req.method === "POST" && req.url.search.includes("/followAuthor")) {
            const authorMatch = req.postData?.match(
              /name="author"\r?\n\r?\n([^\r\n]+)/,
            );
            const author = authorMatch?.[1]?.trim() ?? "";
            followRequests.push({ author });

            const primaryName =
              author.split(/\s*(?:;|\/|\band\b|&|\+)\s*/i)[0]?.trim() || author;
            const primaryKey = normalizeAuthorKey(primaryName);
            if (!followedAuthorsState.some((entry) => entry.key === primaryKey)) {
              followedAuthorsState = [
                ...followedAuthorsState,
                { key: primaryKey, name: primaryName },
              ];
            }
            mutedAuthorsState = mutedAuthorsState.filter(
              (entry) =>
                !(entry.key === primaryKey && (entry.mode ?? "hide") === "hide"),
            );
            if (shouldDeferFollow) {
              await new Promise<void>((resolve) => {
                deferFollowResponse = resolve;
              });
            }

            return {
              status: 200,
              body: JSON.stringify({
                type: "success",
                status: 200,
                data: {
                  message: `Following ${primaryName}.`,
                  undo_followed_author: {
                    key: primaryKey,
                    name: primaryName,
                    action: "follow",
                  },
                  undo_label: `following ${primaryName}`,
                  delta: {
                    profile: {
                      followed_authors: followedAuthorsState,
                      muted_authors: mutedAuthorsState,
                    },
                  },
                },
              }),
            };
          }

          if (req.method === "POST" && req.url.search.includes("/muteAuthor")) {
            const authorMatch = req.postData?.match(
              /name="author"\r?\n\r?\n([^\r\n]+)/,
            );
            const author = authorMatch?.[1]?.trim() ?? "";
            muteRequests.push({ author });

            const primaryName =
              author.split(/\s*(?:;|\/|\band\b|&|\+)\s*/i)[0]?.trim() || author;
            const primaryKey = normalizeAuthorKey(primaryName);
            if (!mutedAuthorsState.some((entry) => entry.key === primaryKey)) {
              mutedAuthorsState = [
                ...mutedAuthorsState,
                { key: primaryKey, name: primaryName },
              ];
            }
            followedAuthorsState = followedAuthorsState.filter(
              (entry) => entry.key !== primaryKey,
            );

            return {
              status: 200,
              body: JSON.stringify({
                type: "success",
                status: 200,
                data: {
                  message: `Muted ${primaryName}. Hidden from Discover and weekly digests.`,
                  undo_muted_author: { key: primaryKey, name: primaryName },
                  undo_label: `muting ${primaryName}`,
                  delta: {
                    profile: {
                      muted_authors: mutedAuthorsState,
                      followed_authors: followedAuthorsState,
                    },
                  },
                },
              }),
            };
          }

          if (req.url.pathname === "/api/recommendations") {
            const urlKey = `${req.url.pathname}${req.url.search}`;
            recommendationsRequests.push(urlKey);
            const offset = Number(req.url.searchParams.get("offset") ?? "0");
            const familiarity =
              req.url.searchParams.get("author_familiarity") ?? "all";

            const followedKeys = new Set(
              followedAuthorsState.map((entry) => entry.key),
            );
            const mutedKeys = new Set(
              mutedAuthorsState
                .filter((entry) => (entry.mode ?? "hide") === "hide")
                .map((entry) => entry.key),
            );
            const matchingPool = catalogPool.filter((book) => {
              const key = normalizeAuthorKey(book.author);
              if (mutedKeys.has(key)) return false;
              if (familiarity === "followed_authors") {
                return followedKeys.has(key);
              }
              return true;
            });

            const slice = matchingPool.slice(offset, offset + pageSize);
            const hasMore = offset + slice.length < matchingPool.length;
            return {
              status: 200,
              headers: {
                "x-bookward-has-more": String(hasMore),
                "x-bookward-recommendation-run": "run-followed-1",
              },
              body: JSON.stringify({
                items: slice,
                has_more: hasMore,
                recommendation_run_id: "run-followed-1",
              }),
            };
          }

          return null;
        },
      },
    );

    await session.loadBundle(bundle);
    await session.evaluate(`(() => {
      const style = document.createElement("style");
      style.textContent = "[data-book-card] { min-height: 950px; }";
      document.head.appendChild(style);
    })()`);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("refetches /api/recommendations and shows No followed authors yet after unfollowing the last followed author", async () => {
    recommendationsRequests.length = 0;
    unfollowRequests.length = 0;
    followRequests.length = 0;
    muteRequests.length = 0;
    mutedAuthorsState = [];
    followedAuthorsState = [{ key: "tamsyn muir", name: "Tamsyn Muir" }];
    pageSize = 2;
    catalogPool = [makeBook(101, "Gideon the Ninth", "Tamsyn Muir")];

    await session.evaluate(`window.__mountReader(${JSON.stringify({
      books: [makeBook(100, "Unfiltered Pick", "Ursula K. Le Guin")],
      recommendations_has_more: false,
      profile: {
        followed_authors: followedAuthorsState,
      },
    })})`);

    await selectFollowedAuthorsFilter();

    await waitForCondition(
      `document.body.innerText.includes("Gideon the Ninth") && !document.body.innerText.includes("Updating recommendations")`,
      "Initial Followed authors slice rendered",
    );

    recommendationsRequests.length = 0;
    await clickCardMenuAction("Gideon the Ninth", "unfollow-author");

    await waitForCondition(
      `document.body.innerText.includes("No followed authors yet") && !document.body.innerText.includes("Updating recommendations") && !document.body.innerText.includes("Gideon the Ninth")`,
      "Empty followed authors state shown without stalled loading",
    );

    expect(unfollowRequests).toHaveLength(1);
    expect(recommendationsRequests).toHaveLength(1);
    const refetchUrl = new URL(
      recommendationsRequests[0],
      "http://bookward.test",
    );
    expect(refetchUrl.searchParams.get("author_familiarity")).toBe(
      "followed_authors",
    );
    expect(refetchUrl.searchParams.get("offset")).toBe("0");
  });

  it("refetches recommendations and clears Updating recommendations when clicking Undo after unfollow", async () => {
    recommendationsRequests.length = 0;
    unfollowRequests.length = 0;
    followRequests.length = 0;
    muteRequests.length = 0;
    mutedAuthorsState = [];
    followedAuthorsState = [{ key: "tamsyn muir", name: "Tamsyn Muir" }];
    pageSize = 2;
    catalogPool = [makeBook(201, "Harrow the Ninth", "Tamsyn Muir")];

    await session.evaluate(`window.__mountReader(${JSON.stringify({
      books: [makeBook(200, "Unfiltered Pick", "Ursula K. Le Guin")],
      recommendations_has_more: false,
      profile: {
        followed_authors: followedAuthorsState,
      },
    })})`);

    await selectFollowedAuthorsFilter();

    await waitForCondition(
      `document.body.innerText.includes("Harrow the Ninth") && !document.body.innerText.includes("Updating recommendations")`,
      "Followed author book loaded before unfollow",
    );

    recommendationsRequests.length = 0;
    await clickCardMenuAction("Harrow the Ninth", "unfollow-author");

    await waitForCondition(
      `document.body.innerText.includes("No followed authors yet") && !document.body.innerText.includes("Updating recommendations")`,
      "Unfollow completed and empty state displayed",
    );
    expect(recommendationsRequests).toHaveLength(1);

    recommendationsRequests.length = 0;
    await clickUndoButton();

    await waitForCondition(
      `document.body.innerText.includes("Harrow the Ninth") && !document.body.innerText.includes("Updating recommendations") && !document.body.innerText.includes("No followed authors yet")`,
      "Undo restored followed author book and cleared loading",
    );

    expect(followRequests).toHaveLength(1);
    expect(recommendationsRequests).toHaveLength(1);
    const undoRefetchUrl = new URL(
      recommendationsRequests[0],
      "http://bookward.test",
    );
    expect(undoRefetchUrl.searchParams.get("author_familiarity")).toBe(
      "followed_authors",
    );
    expect(undoRefetchUrl.searchParams.get("offset")).toBe("0");
  });

  it("clears loading and keeps Load more working after unfollowing one of two followed authors", async () => {
    recommendationsRequests.length = 0;
    unfollowRequests.length = 0;
    followRequests.length = 0;
    muteRequests.length = 0;
    mutedAuthorsState = [];
    followedAuthorsState = [
      { key: "tamsyn muir", name: "Tamsyn Muir" },
      { key: "becky chambers", name: "Becky Chambers" },
    ];
    pageSize = 2;
    catalogPool = [
      makeBook(301, "Nona the Ninth", "Tamsyn Muir"),
      makeBook(302, "A Psalm for the Wild-Built", "Becky Chambers"),
      makeBook(303, "A Prayer for the Crown-Shy", "Becky Chambers"),
      makeBook(304, "The Long Way to a Small, Angry Planet", "Becky Chambers"),
    ];

    await session.evaluate(`window.__mountReader(${JSON.stringify({
      books: [makeBook(300, "Unfiltered Pick", "Ursula K. Le Guin")],
      recommendations_has_more: false,
      profile: {
        followed_authors: followedAuthorsState,
      },
    })})`);

    await selectFollowedAuthorsFilter();

    await waitForCondition(
      `document.body.innerText.includes("Nona the Ninth") && document.body.innerText.includes("A Psalm for the Wild-Built") && !document.body.innerText.includes("Updating recommendations")`,
      "Initial page of two followed authors rendered",
    );

    recommendationsRequests.length = 0;
    await clickCardMenuAction("Nona the Ninth", "unfollow-author");

    await waitForCondition(
      `!document.body.innerText.includes("Nona the Ninth") && document.body.innerText.includes("A Psalm for the Wild-Built") && document.body.innerText.includes("A Prayer for the Crown-Shy") && !document.body.innerText.includes("Updating recommendations")`,
      "Remaining followed author page reloaded and loading cleared",
    );

    expect(recommendationsRequests).toHaveLength(1);
    const reloadUrl = new URL(
      recommendationsRequests[0],
      "http://bookward.test",
    );
    expect(reloadUrl.searchParams.get("offset")).toBe("0");

    // Load more must stay enabled and fetch the next page at offset=2.
    recommendationsRequests.length = 0;
    const clickedLoadMore = await session.evaluate<boolean>(`(() => {
      const btn = Array.from(document.querySelectorAll('button')).find((el) =>
        el.textContent?.includes('Load more'),
      );
      if (!(btn instanceof HTMLElement) || btn.hasAttribute('disabled') || btn.getAttribute('aria-disabled') === 'true') {
        return false;
      }
      btn.click();
      return true;
    })()`);
    expect(clickedLoadMore, "Expected enabled Load more button").toBe(true);

    await waitForCondition(
      `document.body.innerText.includes("The Long Way to a Small, Angry Planet")`,
      "Load more fetched next page of remaining followed author",
    );

    expect(recommendationsRequests).toHaveLength(1);
    const loadMoreUrl = new URL(
      recommendationsRequests[0],
      "http://bookward.test",
    );
    expect(loadMoreUrl.searchParams.get("author_familiarity")).toBe(
      "followed_authors",
    );
    expect(loadMoreUrl.searchParams.get("offset")).toBe("2");
  });

  it("refetches recommendations once without stalling or double-fetching when muting a followed author", async () => {
    recommendationsRequests.length = 0;
    unfollowRequests.length = 0;
    followRequests.length = 0;
    muteRequests.length = 0;
    mutedAuthorsState = [];
    followedAuthorsState = [
      { key: "tamsyn muir", name: "Tamsyn Muir" },
      { key: "becky chambers", name: "Becky Chambers" },
    ];
    pageSize = 1;
    catalogPool = [
      makeBook(401, "Gideon Muted Candidate", "Tamsyn Muir"),
      makeBook(402, "Remaining Followed Book", "Becky Chambers"),
    ];

    await session.evaluate(`window.__mountReader(${JSON.stringify({
      books: [makeBook(400, "Unfiltered Pick", "Ursula K. Le Guin")],
      recommendations_has_more: false,
      profile: {
        followed_authors: followedAuthorsState,
      },
    })})`);

    await selectFollowedAuthorsFilter();

    await waitForCondition(
      `document.body.innerText.includes("Gideon Muted Candidate") && !document.body.innerText.includes("Updating recommendations")`,
      "Initial followed author book rendered before mute",
    );

    recommendationsRequests.length = 0;
    await clickCardMenuAction("Gideon Muted Candidate", "mute-author");

    await waitForCondition(
      `document.body.innerText.includes("Remaining Followed Book") && !document.body.innerText.includes("Gideon Muted Candidate") && !document.body.innerText.includes("Updating recommendations")`,
      "Muted followed author replaced by remaining followed author book without stalling",
    );

    // Wait briefly to confirm refillDrainedActiveSlice does not issue a duplicate fetch.
    await new Promise((resolve) => setTimeout(resolve, 150));

    expect(muteRequests).toHaveLength(1);
    expect(recommendationsRequests).toHaveLength(1);
    const muteReloadUrl = new URL(
      recommendationsRequests[0],
      "http://bookward.test",
    );
    expect(muteReloadUrl.searchParams.get("author_familiarity")).toBe(
      "followed_authors",
    );
    expect(muteReloadUrl.searchParams.get("offset")).toBe("0");
  });

  it("unfollows the matched secondary co-author from a co-authored book card and re-follows that same co-author on Undo", async () => {
    recommendationsRequests.length = 0;
    unfollowRequests.length = 0;
    followRequests.length = 0;
    muteRequests.length = 0;
    mutedAuthorsState = [];
    followedAuthorsState = [{ key: "bob jones", name: "Bob Jones" }];
    pageSize = 2;
    catalogPool = [
      makeBook(501, "Dual Starlight", "Alice Smith & Bob Jones"),
    ];

    await session.evaluate(`window.__mountReader(${JSON.stringify({
      books: [makeBook(501, "Dual Starlight", "Alice Smith & Bob Jones")],
      recommendations_has_more: false,
      profile: {
        followed_authors: followedAuthorsState,
      },
    })})`);

    await waitForCondition(
      `document.body.innerText.includes("Dual Starlight") && Boolean(document.querySelector('[data-following-author-badge]'))`,
      "Co-authored book card rendered with Following badge for secondary co-author",
    );

    const opened = await session.evaluate<boolean>(`(() => {
      const cards = Array.from(document.querySelectorAll('[data-book-card]'));
      const card = cards.find((el) => el.textContent?.includes("Dual Starlight"));
      if (!card) return false;
      const trigger = card.querySelector('button[aria-haspopup="dialog"]');
      if (!(trigger instanceof HTMLElement)) return false;
      trigger.click();
      return true;
    })()`);
    expect(opened, "Expected card menu trigger for Dual Starlight").toBe(true);

    await waitForCondition(
      `Boolean(document.querySelector('button[data-card-action="unfollow-author"]'))`,
      "Unfollow author button visible in card menu",
    );

    const unfollowAriaLabel = await session.evaluate<string | null>(
      `document.querySelector('button[data-card-action="unfollow-author"]')?.getAttribute('aria-label') ?? null`,
    );
    expect(unfollowAriaLabel).toBe("Unfollow author Bob Jones");

    const clickedUnfollow = await session.evaluate<boolean>(`(() => {
      const btn = document.querySelector('button[data-card-action="unfollow-author"]');
      if (!(btn instanceof HTMLElement)) return false;
      btn.click();
      return true;
    })()`);
    expect(clickedUnfollow, "Expected to click unfollow-author button").toBe(true);

    await waitForCondition(
      `!document.querySelector('[data-following-author-badge]') && Boolean(document.querySelector('button[data-undo-button]'))`,
      "Following badge cleared and Undo banner rendered after unfollowing secondary co-author",
    );

    expect(unfollowRequests).toEqual([{ key: "bob jones", name: "Bob Jones" }]);

    const undoAriaLabel = await session.evaluate<string | null>(
      `document.querySelector('button[data-undo-button]')?.getAttribute('aria-label') ?? null`,
    );
    expect(undoAriaLabel).toBe("Undo unfollowing Bob Jones");

    await clickUndoButton();

    await waitForCondition(
      `Boolean(document.querySelector('[data-following-author-badge]'))`,
      "Following badge restored after clicking Undo",
    );

    expect(followRequests).toEqual([{ author: "Bob Jones" }]);
    expect(followedAuthorsState).toEqual([{ key: "bob jones", name: "Bob Jones" }]);
  });

  it("preserves label-mode author rules and custom badges optimistically and after following an author", async () => {
    recommendationsRequests.length = 0;
    unfollowRequests.length = 0;
    followRequests.length = 0;
    muteRequests.length = 0;
    followedAuthorsState = [];
    mutedAuthorsState = [
      {
        key: "tamsyn muir",
        name: "Tamsyn Muir",
        mode: "label",
        label_text: "Wait for paperback",
      },
    ];
    pageSize = 2;
    catalogPool = [makeBook(601, "Gideon the Ninth", "Tamsyn Muir")];

    await session.evaluate(`window.__mountReader(${JSON.stringify({
      books: [makeBook(601, "Gideon the Ninth", "Tamsyn Muir")],
      recommendations_has_more: false,
      profile: {
        followed_authors: followedAuthorsState,
        muted_authors: mutedAuthorsState,
      },
    })})`);

    await waitForCondition(
      `document.querySelector('[data-personal-rule-badges="601"]')?.textContent?.includes("Wait for paperback")`,
      "Initial custom label badge rendered on book card",
    );

    shouldDeferFollow = true;
    deferFollowResponse = null;
    try {
      await clickCardMenuAction("Gideon the Ninth", "follow-author");

      // While the follow action is still in flight, the optimistic update must
      // mark the author as followed without dropping the custom label badge.
      await waitForCondition(
        `Boolean(document.querySelector('[data-following-author-badge]'))`,
        "Optimistic Following badge rendered while follow request is in flight",
      );
      const badgeWhileInFlight = await session.evaluate<string>(
        `document.querySelector('[data-personal-rule-badges="601"]')?.textContent ?? ""`,
      );
      expect(badgeWhileInFlight).toContain("Wait for paperback");
    } finally {
      shouldDeferFollow = false;
      releaseDeferredFollow();
    }

    await waitForCondition(
      `Boolean(document.querySelector('button[data-undo-button]'))`,
      "Follow action completed with undo banner",
    );

    const badgeAfterCommit = await session.evaluate<string>(
      `document.querySelector('[data-personal-rule-badges="601"]')?.textContent ?? ""`,
    );
    expect(badgeAfterCommit).toContain("Wait for paperback");
    expect(followRequests).toEqual([{ author: "Tamsyn Muir" }]);
    expect(followedAuthorsState).toEqual([
      { key: "tamsyn muir", name: "Tamsyn Muir" },
    ]);
    expect(mutedAuthorsState).toEqual([
      {
        key: "tamsyn muir",
        name: "Tamsyn Muir",
        mode: "label",
        label_text: "Wait for paperback",
      },
    ]);
  });
});
