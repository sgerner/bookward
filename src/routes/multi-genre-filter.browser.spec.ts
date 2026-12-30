import { writeFileSync } from "node:fs";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Multi-genre intersection filtering in Discover and Shortlist", () => {
  let session: CdpBrowserSession;
  let capturedRecommendationQueries: string[] = [];
  let storedPresets: Array<{
    id: string;
    name: string;
    view: "discover" | "saved" | "history";
    filters: Record<string, unknown>;
  }> = [];

  type FixtureBook = {
    id: number;
    title: string;
    author: string;
    status: string;
    recommendation_run_id: string;
    genres: string[];
    genre_groups: string[];
    synopsis: string;
    cover_url: string;
    source_url: string;
    source_id: number;
    source_name: string;
    source_enabled: boolean;
    quality_status: string;
    published_on: string;
    published_kind: string;
    series_label: string | null;
    score: number;
    metadata_confidence: number;
    explanation: string[];
    reason: string;
  };

  const makeBook = (
    id: number,
    title: string,
    author: string,
    status: string,
    genres: string[],
  ): FixtureBook => ({
    id,
    title,
    author,
    status,
    recommendation_run_id: status === "recommended" ? "run-multi-genre-1" : "",
    genres,
    genre_groups: genres,
    synopsis: `Synopsis for ${title}`,
    cover_url: "",
    source_url: `https://books.example/${id}`,
    source_id: 7,
    source_name: "Speculative Review",
    source_enabled: true,
    quality_status: "accepted",
    published_on: "2026-04-01",
    published_kind: "published",
    series_label: null,
    score: 93,
    metadata_confidence: 0.95,
    explanation: ["Matches reader taste"],
    reason: "Matches reader taste",
  });

  const discoverBooks: FixtureBook[] = [
    makeBook(101, "Orbital Clues", "Elena Rostova", "recommended", [
      "Science Fiction",
      "Mystery",
    ]),
    makeBook(102, "Starlight Drift", "Haruki Sato", "recommended", [
      "Science Fiction",
      "Fantasy",
    ]),
    makeBook(103, "Fog Over Prague", "Tomas Novak", "recommended", [
      "Mystery",
      "Horror",
    ]),
    makeBook(104, "Void Haunting", "Clara Mendes", "recommended", [
      "Science Fiction",
      "Mystery",
      "Horror",
    ]),
  ];

  const savedBooks: FixtureBook[] = [
    makeBook(201, "Amber Nebula", "Tariq Mansour", "saved", [
      "Science Fiction",
      "Mystery",
    ]),
    makeBook(202, "Glass Citadel", "Giulia Conti", "saved", [
      "Science Fiction",
      "Fantasy",
    ]),
    makeBook(203, "Midnight Ledger", "Adjoa Andoh", "saved", [
      "Mystery",
      "Horror",
    ]),
  ];

  function filterFixtureBooks(
    books: FixtureBook[],
    searchParams: URLSearchParams,
  ): FixtureBook[] {
    const included = searchParams
      .getAll("genre")
      .map((value) => value.trim().toLowerCase())
      .filter(Boolean);
    const excluded = searchParams
      .getAll("exclude_genre")
      .map((value) => value.trim().toLowerCase())
      .filter(Boolean);
    return books.filter((book) => {
      const bookGenres = new Set(book.genres.map((g) => g.trim().toLowerCase()));
      if (included.some((genre) => !bookGenres.has(genre))) return false;
      if (excluded.some((genre) => bookGenres.has(genre))) return false;
      return true;
    });
  }

  async function waitForCondition(expression: string, label: string) {
    const ok = await session.evaluate<boolean>(`(async () => {
      const deadline = Date.now() + 6000;
      while (Date.now() < deadline) {
        if (${expression}) return true;
        await new Promise((resolve) => setTimeout(resolve, 25));
      }
      return Boolean(${expression});
    })()`);
    expect(ok, `Timed out waiting for: ${label}`).toBe(true);
  }

  async function visibleCardIds(): Promise<number[]> {
    return session.evaluate<number[]>(
      `Array.from(document.querySelectorAll('article[data-book-card]')).map((el) => Number(el.getAttribute('data-book-card')))`,
    );
  }

  async function selectDropdownByLabel(labelPrefix: string, value: string) {
    await session.evaluate(`(() => {
      const labels = Array.from(document.querySelectorAll('label'));
      const label = labels.find((el) => (el.textContent || '').trim().startsWith(${JSON.stringify(labelPrefix)}));
      const select = label instanceof HTMLLabelElement ? label.control : null;
      if (!(select instanceof HTMLSelectElement)) {
        throw new Error('Missing select for ' + ${JSON.stringify(labelPrefix)});
      }
      select.value = ${JSON.stringify(value)};
      select.dispatchEvent(new Event('change', { bubbles: true }));
    })()`);
  }

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_multi_genre_entry.svelte.ts",
      includeTailwindAndLayoutCss: true,
      files: {
        "src/routes/__virtual_multi_genre_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { page, setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";

          const discoverBooks = ${JSON.stringify(discoverBooks)};
          const savedBooks = ${JSON.stringify(savedBooks)};

          const buildReaderData = () => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-multi-genre-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-multi-genre-1",
            books: [...discoverBooks, ...savedBooks],
            recommendations_has_more: false,
            recommendation_genres: ["Fantasy", "Horror", "Mystery", "Science Fiction"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [
              { id: 11, title: "Dune", author: "Frank Herbert", rating: 5, read_at: "2026-01-15" },
            ],
            readCount: 1,
            shortlistCount: savedBooks.length,
            candidateCount: discoverBooks.length + savedBooks.length,
            acceptedCandidateCount: discoverBooks.length + savedBooks.length,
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
              saved_filter_presets: [],
            },
            initialSourcesView: null,
            initialSettingsView: null,
          });

          const liveData = $state({ value: buildReaderData() });
          let activeMount: Record<string, unknown> | null = null;

          function mountReader(
            view: "discover" | "saved" = "discover",
            initialPresets: Array<Record<string, unknown>> = [],
          ) {
            const mountUrl = view === "discover" ? "http://bookward.test/" : "http://bookward.test/?view=" + view;
            const target = document.getElementById("app")!;
            if (activeMount) {
              unmount(activeMount);
              activeMount = null;
            }
            target.innerHTML = "";
            const nextData = buildReaderData();
            nextData.profile.saved_filter_presets = initialPresets;
            liveData.value = nextData;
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
            __enableNetworkFormActions: true,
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
          if (req.method === "POST" && req.url.search.includes("/saveFilterPreset")) {
            const postText = req.postData ?? "";
            const extractField = (fieldName: string): string => {
              const match = postText.match(
                new RegExp(
                  `name="${fieldName}"\\r?\\n\\r?\\n([\\s\\S]*?)\\r?\\n------`,
                ),
              );
              return match ? match[1].trim() : "";
            };
            const name = extractField("name") || "Saved view";
            const view = (extractField("view") || "discover") as
              | "discover"
              | "saved"
              | "history";
            const filtersRaw = extractField("filters");
            const parsedFilters = filtersRaw
              ? (JSON.parse(filtersRaw) as Record<string, unknown>)
              : {};
            const id = name
              .toLowerCase()
              .replace(/[^a-z0-9_-]+/g, "-")
              .replace(/^[-_]+|[-_]+$/g, "");
            storedPresets = [
              ...storedPresets,
              {
                id,
                name,
                view,
                filters: parsedFilters,
              },
            ];
            return {
              status: 200,
              body: JSON.stringify({
                type: "success",
                status: 200,
                data: {
                  message: `Saved view "${name}".`,
                  delta: {
                    profile: {
                      saved_filter_presets: [...storedPresets],
                    },
                  },
                },
              }),
            };
          }
          if (req.url.pathname === "/api/recommendations") {
            capturedRecommendationQueries.push(req.url.search);
            const status = req.url.searchParams.get("status") ?? "recommended";
            const pool = status === "saved" ? savedBooks : discoverBooks;
            const items = filterFixtureBooks(pool, req.url.searchParams);
            return {
              status: 200,
              body: JSON.stringify({ items, has_more: false }),
            };
          }
          if (req.url.pathname === "/api/events") {
            return { status: 200, body: JSON.stringify({ ok: true }) };
          }
          return null;
        },
      },
    );
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  it("intersects multiple included genres in Discover via dropdown, book card chips, and enforces mutual exclusion", async () => {
    capturedRecommendationQueries = [];
    await session.evaluate(`window.__mountReader("discover")`);
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 4`,
      "all four Discover cards rendered",
    );

    // Add first genre via Genre dropdown
    await selectDropdownByLabel("Genre", "Science Fiction");
    await waitForCondition(
      `Boolean(document.querySelector('[data-included-genre-chip="Science Fiction"]')) && document.querySelectorAll('article[data-book-card]').length === 3`,
      "Science Fiction chip rendered and 3 matching cards shown",
    );
    expect(await visibleCardIds()).toEqual([101, 102, 104]);

    // Add second genre via Genre dropdown (AND intersection)
    await selectDropdownByLabel("Genre", "Mystery");
    await waitForCondition(
      `Boolean(document.querySelector('[data-included-genre-chip="Mystery"]')) && document.querySelectorAll('article[data-book-card]').length === 2`,
      "Mystery chip added and 2 matching intersection cards shown",
    );
    expect(await visibleCardIds()).toEqual([101, 104]);

    // Verify URL carries repeated genre params
    const urlGenres = await session.evaluate<string[]>(
      `new URL(window.location.href).searchParams.getAll("genre")`,
    );
    expect(urlGenres).toEqual(["Science Fiction", "Mystery"]);

    // Verify API request forwarded repeated genre params
    const lastQuery = capturedRecommendationQueries.at(-1) ?? "";
    expect(new URLSearchParams(lastQuery).getAll("genre")).toEqual([
      "Science Fiction",
      "Mystery",
    ]);

    if (process.env.CAPTURE_MULTI_GENRE_SCREENSHOT) {
      const png = await session.captureScreenshot();
      writeFileSync(process.env.CAPTURE_MULTI_GENRE_SCREENSHOT, png);
    }

    // Open BookDetailsModal and click a pressed genre ChipToggle to remove Mystery without clearing Science Fiction
    await session.evaluate(`(() => {
      const btn = document.querySelector('article[data-book-card="101"] [data-card-action="details"]');
      if (!(btn instanceof HTMLButtonElement)) throw new Error("Missing details button for card 101");
      btn.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-book-details="101"] button[aria-label="Mystery filter"]'))`,
      "Mystery chip visible in BookDetailsModal for card 101",
    );
    await session.evaluate(`(() => {
      const chip = document.querySelector('[data-book-details="101"] button[aria-label="Mystery filter"]');
      if (!(chip instanceof HTMLButtonElement)) throw new Error("Missing Mystery chip in modal 101");
      chip.click();
    })()`);
    await waitForCondition(
      `!document.querySelector('[data-included-genre-chip="Mystery"]') && Boolean(document.querySelector('[data-included-genre-chip="Science Fiction"]')) && document.querySelectorAll('article[data-book-card]').length === 3`,
      "Mystery removed via card ChipToggle while Science Fiction remains",
    );

    // Re-open BookDetailsModal and click unpressed Mystery ChipToggle to add it alongside Science Fiction
    await session.evaluate(`(() => {
      const btn = document.querySelector('article[data-book-card="101"] [data-card-action="details"]');
      if (!(btn instanceof HTMLButtonElement)) throw new Error("Missing details button for card 101");
      btn.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-book-details="101"] button[aria-label="Mystery filter"]'))`,
      "Mystery chip visible in BookDetailsModal for card 101 again",
    );
    await session.evaluate(`(() => {
      const chip = document.querySelector('[data-book-details="101"] button[aria-label="Mystery filter"]');
      if (!(chip instanceof HTMLButtonElement)) throw new Error("Missing Mystery chip in modal 101");
      chip.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-included-genre-chip="Mystery"]')) && Boolean(document.querySelector('[data-included-genre-chip="Science Fiction"]')) && document.querySelectorAll('article[data-book-card]').length === 2`,
      "Mystery added back via card ChipToggle alongside Science Fiction",
    );

    // Mutual exclusion: excluding Mystery removes it from included genres
    await selectDropdownByLabel("Exclude genre", "Mystery");
    await waitForCondition(
      `!document.querySelector('[data-included-genre-chip="Mystery"]') && Boolean(document.querySelector('[data-excluded-genre-chip="Mystery"]')) && document.querySelectorAll('article[data-book-card]').length === 1`,
      "Excluding Mystery removes it from included genres",
    );
    expect(await visibleCardIds()).toEqual([102]);

    // Mutual exclusion reverse: including Mystery again removes it from excluded genres
    await selectDropdownByLabel("Genre", "Mystery");
    await waitForCondition(
      `Boolean(document.querySelector('[data-included-genre-chip="Mystery"]')) && !document.querySelector('[data-excluded-genre-chip="Mystery"]') && document.querySelectorAll('article[data-book-card]').length === 2`,
      "Re-including Mystery removes it from excluded genres",
    );
    expect(await visibleCardIds()).toEqual([101, 104]);

    // Clear genres button clears all included genres
    await session.evaluate(`(() => {
      const btn = document.querySelector('[data-clear-included-genres]');
      if (!(btn instanceof HTMLButtonElement)) throw new Error("Missing Clear genres button");
      btn.click();
    })()`);
    await waitForCondition(
      `!document.querySelector('[data-included-genres-bar]') && document.querySelectorAll('article[data-book-card]').length === 4`,
      "Clear genres restores all Discover cards",
    );
  });

  it("intersects multiple included genres in Shortlist with URL sync and mutual exclusion", async () => {
    await session.evaluate(`window.__mountReader("saved")`);
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 3`,
      "all three Shortlist cards rendered",
    );

    // Add Science Fiction then Mystery via dropdown
    await selectDropdownByLabel("Genre", "Science Fiction");
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 2`,
      "two Shortlist Science Fiction cards shown",
    );
    expect(await visibleCardIds()).toEqual([201, 202]);

    await selectDropdownByLabel("Genre", "Mystery");
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 1`,
      "one Shortlist Science Fiction + Mystery card shown",
    );
    expect(await visibleCardIds()).toEqual([201]);

    const urlGenres = await session.evaluate<string[]>(
      `new URL(window.location.href).searchParams.getAll("genre")`,
    );
    expect(urlGenres).toEqual(["Science Fiction", "Mystery"]);

    // Remove Science Fiction via removable chip in bar
    await session.evaluate(`(() => {
      const chip = document.querySelector('[data-included-genre-chip="Science Fiction"]');
      if (!(chip instanceof HTMLButtonElement)) throw new Error("Missing Science Fiction chip");
      chip.click();
    })()`);
    await waitForCondition(
      `!document.querySelector('[data-included-genre-chip="Science Fiction"]') && document.querySelectorAll('article[data-book-card]').length === 2`,
      "removing Science Fiction chip shows both Mystery Shortlist cards",
    );
    expect(await visibleCardIds()).toEqual([201, 203]);
  });

  it("saves and reapplies a multi-genre preset in Discover and preserves legacy single-genre presets", async () => {
    capturedRecommendationQueries = [];
    storedPresets = [
      {
        id: "legacy-fantasy-discover",
        name: "Legacy Fantasy",
        view: "discover",
        filters: {
          q: "",
          genre: "Fantasy",
          exclude_genres: [],
          published_after: null,
          published_before: null,
          length: "",
          series_mode: "all",
          author_familiarity: "all",
          release_status: "all",
          source_id: null,
          sort: null,
          tag: "",
          tags: [],
          exclude_tags: [],
          owned_only: false,
          book_format: "",
          search_mode: "literal",
        },
      },
    ];
    await session.evaluate(
      `window.__mountReader("discover", ${JSON.stringify(storedPresets)})`,
    );
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 4`,
      "all four Discover cards rendered",
    );

    // Select Science Fiction + Mystery intersection
    await selectDropdownByLabel("Genre", "Science Fiction");
    await selectDropdownByLabel("Genre", "Mystery");
    await waitForCondition(
      `Boolean(document.querySelector('[data-included-genre-chip="Science Fiction"]')) && Boolean(document.querySelector('[data-included-genre-chip="Mystery"]')) && document.querySelectorAll('article[data-book-card]').length === 2`,
      "both Discover genre chips active before saving preset",
    );

    // Save current multi-genre view
    await session.evaluate(`(() => {
      const openBtn = document.querySelector('[data-open-save-view-btn]');
      if (!(openBtn instanceof HTMLButtonElement)) throw new Error("Missing Save view button");
      openBtn.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-save-view-name-input]'))`,
      "save view name input opened",
    );
    await session.evaluate(`(() => {
      const input = document.querySelector('[data-save-view-name-input]');
      if (!(input instanceof HTMLInputElement)) throw new Error("Missing save view name input");
      input.value = "Sci-Fi Mystery";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      const submit = document.querySelector('[data-save-view-submit]');
      if (!(submit instanceof HTMLButtonElement)) throw new Error("Missing Save submit button");
      submit.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-saved-view-chip="sci-fi-mystery"]'))`,
      "new Discover saved view chip rendered",
    );

    // Verify saved payload contains the complete genres intersection
    const savedDiscoverPreset = storedPresets.find((p) => p.id === "sci-fi-mystery");
    expect(savedDiscoverPreset?.filters.genres).toEqual(["Science Fiction", "Mystery"]);
    expect(savedDiscoverPreset?.filters.genre).toBe("Science Fiction");

    // Clear all genres so all 4 Discover cards return
    await session.evaluate(`(() => {
      const btn = document.querySelector('[data-clear-included-genres]');
      if (!(btn instanceof HTMLButtonElement)) throw new Error("Missing Clear genres button");
      btn.click();
    })()`);
    await waitForCondition(
      `!document.querySelector('[data-included-genres-bar]') && document.querySelectorAll('article[data-book-card]').length === 4`,
      "genres cleared and all 4 Discover cards restored",
    );

    // Reapply the multi-genre preset and verify both genres and exact intersection restore
    capturedRecommendationQueries = [];
    await session.evaluate(`(() => {
      const chip = document.querySelector('[data-saved-view-chip="sci-fi-mystery"]');
      if (!(chip instanceof HTMLButtonElement)) throw new Error("Missing sci-fi-mystery saved view chip");
      chip.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-included-genre-chip="Science Fiction"]')) && Boolean(document.querySelector('[data-included-genre-chip="Mystery"]')) && document.querySelectorAll('article[data-book-card]').length === 2`,
      "reapplying Discover preset restores both genres and narrows to 2 books",
    );
    expect(await visibleCardIds()).toEqual([101, 104]);
    expect(
      await session.evaluate<string>(
        `document.querySelector('[data-saved-view-chip="sci-fi-mystery"]')?.getAttribute('aria-pressed') ?? ''`,
      ),
    ).toBe("true");
    expect(
      await session.evaluate<string[]>(
        `new URL(window.location.href).searchParams.getAll("genre")`,
      ),
    ).toEqual(["Science Fiction", "Mystery"]);
    const lastDiscoverQuery = capturedRecommendationQueries.at(-1) ?? "";
    expect(new URLSearchParams(lastDiscoverQuery).getAll("genre")).toEqual([
      "Science Fiction",
      "Mystery",
    ]);

    // Apply legacy single-genre preset (no genres array) and verify backward compatibility
    await session.evaluate(`(() => {
      const chip = document.querySelector('[data-saved-view-chip="legacy-fantasy-discover"]');
      if (!(chip instanceof HTMLButtonElement)) throw new Error("Missing legacy Discover preset chip");
      chip.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-included-genre-chip="Fantasy"]')) && !document.querySelector('[data-included-genre-chip="Mystery"]') && document.querySelectorAll('article[data-book-card]').length === 1`,
      "legacy single-genre Discover preset restores Fantasy only",
    );
    expect(await visibleCardIds()).toEqual([102]);
  });

  it("saves and reapplies a multi-genre preset in Shortlist and preserves legacy single-genre presets", async () => {
    storedPresets = [
      {
        id: "legacy-horror-saved",
        name: "Legacy Horror",
        view: "saved",
        filters: {
          q: "",
          genre: "Horror",
          exclude_genres: [],
          published_after: null,
          published_before: null,
          length: "",
          series_mode: "all",
          author_familiarity: "all",
          release_status: "all",
          source_id: null,
          sort: "score",
          tag: "",
          tags: [],
          exclude_tags: [],
          owned_only: false,
          book_format: "",
          search_mode: "literal",
        },
      },
    ];
    await session.evaluate(
      `window.__mountReader("saved", ${JSON.stringify(storedPresets)})`,
    );
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 3`,
      "all three Shortlist cards rendered",
    );

    // Select Science Fiction + Mystery intersection
    await selectDropdownByLabel("Genre", "Science Fiction");
    await selectDropdownByLabel("Genre", "Mystery");
    await waitForCondition(
      `Boolean(document.querySelector('[data-included-genre-chip="Science Fiction"]')) && Boolean(document.querySelector('[data-included-genre-chip="Mystery"]')) && document.querySelectorAll('article[data-book-card]').length === 1`,
      "both Shortlist genre chips active before saving preset",
    );
    expect(await visibleCardIds()).toEqual([201]);

    // Open Shortlist Views panel and save current multi-genre Shortlist view
    await session.evaluate(`(() => {
      const viewsBtn = document.querySelector('[data-shortlist-panel-toggle="views"]');
      if (!(viewsBtn instanceof HTMLButtonElement)) throw new Error("Missing Shortlist Views button");
      viewsBtn.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-open-save-view-btn]'))`,
      "Shortlist Saved views bar opened",
    );
    await session.evaluate(`(() => {
      const openBtn = document.querySelector('[data-open-save-view-btn]');
      if (!(openBtn instanceof HTMLButtonElement)) throw new Error("Missing Save view button");
      openBtn.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-save-view-name-input]'))`,
      "save view name input opened in Shortlist",
    );
    await session.evaluate(`(() => {
      const input = document.querySelector('[data-save-view-name-input]');
      if (!(input instanceof HTMLInputElement)) throw new Error("Missing save view name input");
      input.value = "Shortlist Sci-Fi Mystery";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      const submit = document.querySelector('[data-save-view-submit]');
      if (!(submit instanceof HTMLButtonElement)) throw new Error("Missing Save submit button");
      submit.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-saved-view-chip="shortlist-sci-fi-mystery"]'))`,
      "new Shortlist saved view chip rendered",
    );

    const savedShortlistPreset = storedPresets.find(
      (p) => p.id === "shortlist-sci-fi-mystery",
    );
    expect(savedShortlistPreset?.filters.genres).toEqual([
      "Science Fiction",
      "Mystery",
    ]);
    expect(savedShortlistPreset?.filters.genre).toBe("Science Fiction");

    // Clear genres so all 3 Shortlist cards return
    await session.evaluate(`(() => {
      const btn = document.querySelector('[data-clear-included-genres]');
      if (!(btn instanceof HTMLButtonElement)) throw new Error("Missing Clear genres button");
      btn.click();
    })()`);
    await waitForCondition(
      `!document.querySelector('[data-included-genres-bar]') && document.querySelectorAll('article[data-book-card]').length === 3`,
      "Shortlist genres cleared and all 3 cards restored",
    );

    // Reapply the saved multi-genre preset
    await session.evaluate(`(() => {
      const chip = document.querySelector('[data-saved-view-chip="shortlist-sci-fi-mystery"]');
      if (!(chip instanceof HTMLButtonElement)) throw new Error("Missing shortlist-sci-fi-mystery chip");
      chip.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-included-genre-chip="Science Fiction"]')) && Boolean(document.querySelector('[data-included-genre-chip="Mystery"]')) && document.querySelectorAll('article[data-book-card]').length === 1`,
      "reapplying Shortlist preset restores both genres and narrows to card 201",
    );
    expect(await visibleCardIds()).toEqual([201]);
    expect(
      await session.evaluate<string>(
        `document.querySelector('[data-saved-view-chip="shortlist-sci-fi-mystery"]')?.getAttribute('aria-pressed') ?? ''`,
      ),
    ).toBe("true");
    expect(
      await session.evaluate<string[]>(
        `new URL(window.location.href).searchParams.getAll("genre")`,
      ),
    ).toEqual(["Science Fiction", "Mystery"]);

    // Apply legacy single-genre Shortlist preset and verify backward compatibility
    await session.evaluate(`(() => {
      const chip = document.querySelector('[data-saved-view-chip="legacy-horror-saved"]');
      if (!(chip instanceof HTMLButtonElement)) throw new Error("Missing legacy Shortlist preset chip");
      chip.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-included-genre-chip="Horror"]')) && !document.querySelector('[data-included-genre-chip="Science Fiction"]') && document.querySelectorAll('article[data-book-card]').length === 1`,
      "legacy single-genre Shortlist preset restores Horror only",
    );
    expect(await visibleCardIds()).toEqual([203]);
  });
});
