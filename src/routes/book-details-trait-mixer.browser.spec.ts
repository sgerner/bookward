import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("BookDetailsModal collapsible trait mixer", () => {
  let session: CdpBrowserSession;

  type FixtureBook = {
    id: number;
    title: string;
    author: string;
    narrator: string | null;
    translator: string | null;
    setting_places: string[];
    setting_periods: string[];
    first_publication_year: number | null;
    page_count: number | null;
    original_language: string | null;
    moods: string[];
    pace: string | null;
    status: string;
    recommendation_run_id: string;
    genres: string[];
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
    status: string,
    traits: Partial<FixtureBook>,
  ): FixtureBook => ({
    id,
    title,
    author: "Elena Rostova",
    narrator: null,
    translator: null,
    setting_places: [],
    setting_periods: [],
    first_publication_year: null,
    page_count: null,
    original_language: null,
    moods: [],
    pace: null,
    synopsis: `Synopsis for ${title}`,
    cover_url: "",
    source_url: `https://books.example/${id}`,
    source_id: 7,
    source_name: "Speculative Review",
    source_enabled: true,
    quality_status: "accepted",
    published_on: "2026-04-01",
    published_kind: "published",
    genres: [],
    series_label: null,
    score: 92,
    metadata_confidence: 0.95,
    explanation: ["Matches reader taste"],
    reason: "Matches reader taste",
    status,
    recommendation_run_id: status === "recommended" ? "run-mixer-1" : "",
    ...traits,
  });

  const discoverBooks: FixtureBook[] = [
    makeBook(101, "Gaslight Shadow", "recommended", {
      author: "Elena Rostova",
      genres: ["Gothic", "Mystery"],
      moods: ["dark", "mysterious"],
      pace: "fast",
      setting_places: ["London", "Venice"],
      setting_periods: ["Victorian era", "19th century"],
      first_publication_year: 1994,
      page_count: 360,
      original_language: "English",
    }),
    makeBook(102, "Clockwork Fog", "recommended", {
      author: "Haruki Sato",
      genres: ["Gothic", "Mystery"],
      moods: ["dark"],
      pace: "fast",
      setting_places: ["London"],
      setting_periods: ["Victorian era"],
      first_publication_year: 1998,
      page_count: 340,
      original_language: "English",
    }),
    makeBook(103, "Sparse Note", "recommended", {
      author: "Minimal Author",
      genres: ["Essays"],
      moods: [],
      pace: null,
      setting_places: [],
      setting_periods: [],
      first_publication_year: null,
      page_count: null,
      original_language: null,
    }),
  ];

  const savedBooks: FixtureBook[] = [
    makeBook(201, "Lisbon Rain", "saved", {
      author: "Clara Mendes",
      genres: ["Literary Fiction", "Historical Fiction"],
      moods: ["reflective"],
      pace: "slow",
      setting_places: ["Lisbon"],
      setting_periods: ["1920s"],
      first_publication_year: 2014,
      page_count: 540,
      original_language: "Portuguese",
    }),
    makeBook(202, "Tagus Bridge", "saved", {
      author: "Mateus Silva",
      genres: ["Literary Fiction"],
      moods: ["reflective"],
      pace: "slow",
      setting_places: ["Porto"],
      setting_periods: ["1930s"],
      first_publication_year: 2017,
      page_count: 580,
      original_language: "Portuguese",
    }),
    makeBook(203, "Short Haiku", "saved", {
      author: "Clara Mendes",
      genres: ["Poetry"],
      moods: ["hopeful"],
      pace: "fast",
      setting_places: ["Kyoto"],
      setting_periods: ["1990s"],
      first_publication_year: 1995,
      page_count: 140,
      original_language: "Japanese",
    }),
  ];

  const decisionBooks: FixtureBook[] = [
    makeBook(301, "Archive of Fog", "rejected", {
      author: "Giulia Conti",
      genres: ["Historical Fiction"],
      moods: ["dark"],
      pace: "medium",
      setting_places: ["London"],
      setting_periods: ["Victorian era"],
      first_publication_year: 1992,
      page_count: 420,
      original_language: "Italian",
    }),
  ];

  function filterFixtureBooks(
    books: FixtureBook[],
    searchParams: URLSearchParams,
  ): FixtureBook[] {
    const genres = [
      ...searchParams.getAll("genre"),
      ...(searchParams.get("genres") ?? "")
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean),
    ].map((item) => item.toLowerCase());
    const moods = [
      ...searchParams.getAll("mood"),
      ...(searchParams.get("moods") ?? "")
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean),
    ].map((item) => item.toLowerCase());
    const pace = (searchParams.get("pace") ?? "").trim().toLowerCase();
    const place = (searchParams.get("setting_place") ?? "").trim().toLowerCase();
    const period = (searchParams.get("setting_period") ?? "").trim().toLowerCase();
    const publishedAfterRaw = searchParams.get("published_after");
    const publishedBeforeRaw = searchParams.get("published_before");
    const publishedAfter = publishedAfterRaw ? Number(publishedAfterRaw) : null;
    const publishedBefore = publishedBeforeRaw ? Number(publishedBeforeRaw) : null;
    const length = (searchParams.get("length") ?? "").trim().toLowerCase();
    const originalLanguage = (searchParams.get("original_language") ?? "")
      .trim()
      .toLowerCase();

    return books.filter((book) => {
      if (
        genres.length > 0 &&
        !genres.every((g) => book.genres.some((bg) => bg.toLowerCase() === g))
      ) {
        return false;
      }
      if (
        moods.length > 0 &&
        !moods.every((m) => book.moods.some((bm) => bm.toLowerCase() === m))
      ) {
        return false;
      }
      if (pace && (book.pace ?? "").toLowerCase() !== pace) {
        return false;
      }
      if (
        place &&
        !book.setting_places.some((p) => p.toLowerCase() === place)
      ) {
        return false;
      }
      if (
        period &&
        !book.setting_periods.some((p) => p.toLowerCase() === period)
      ) {
        return false;
      }
      if (publishedAfter !== null) {
        if (
          book.first_publication_year === null ||
          book.first_publication_year < publishedAfter
        ) {
          return false;
        }
      }
      if (publishedBefore !== null) {
        if (
          book.first_publication_year === null ||
          book.first_publication_year > publishedBefore
        ) {
          return false;
        }
      }
      if (length) {
        if (book.page_count === null) return false;
        if (length === "short" && !(book.page_count < 300)) return false;
        if (length === "medium" && !(book.page_count >= 300 && book.page_count <= 499)) {
          return false;
        }
        if (length === "long" && !(book.page_count >= 500)) return false;
      }
      if (
        originalLanguage &&
        (book.original_language ?? "").toLowerCase() !== originalLanguage
      ) {
        return false;
      }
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

  async function mountView(view: "discover" | "saved" | "decisions") {
    const expectedCount =
      view === "discover"
        ? discoverBooks.length
        : view === "saved"
          ? savedBooks.length
          : decisionBooks.length;
    await session.evaluate(`window.__mountReader(${JSON.stringify(view)})`);
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === ${expectedCount}`,
      `${expectedCount} cards rendered in ${view}`,
    );
  }

  async function openBookDetails(bookId: number) {
    await session.evaluate(`(() => {
      const btn = document.querySelector('article[data-book-card="${bookId}"] [data-card-action="details"]');
      if (!(btn instanceof HTMLButtonElement)) throw new Error("Missing details button for book ${bookId}");
      btn.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-book-details="${bookId}"]'))`,
      `BookDetailsModal open for ${bookId}`,
    );
  }

  async function visibleCardIds(): Promise<number[]> {
    return session.evaluate<number[]>(
      `Array.from(document.querySelectorAll('article[data-book-card]')).map((el) => Number(el.getAttribute('data-book-card')))`,
    );
  }

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_book_trait_mixer_entry.svelte.ts",
      includeTailwindAndLayoutCss: true,
      files: {
        "src/routes/__virtual_book_trait_mixer_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { page, setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";

          const discoverBooks = ${JSON.stringify(discoverBooks)};
          const savedBooks = ${JSON.stringify(savedBooks)};
          const decisionBooks = ${JSON.stringify(decisionBooks)};

          const buildReaderData = () => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-trait-mixer-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-mixer-1",
            books: [...discoverBooks, ...savedBooks],
            recommendations_has_more: false,
            recommendation_genres: ["Gothic", "Mystery", "Essays", "Literary Fiction", "Historical Fiction", "Poetry"],
            decisions: [...decisionBooks],
            decisions_has_more: false,
            decision_genres: ["Historical Fiction"],
            history: [],
            readCount: 0,
            shortlistCount: savedBooks.length,
            candidateCount: discoverBooks.length + savedBooks.length + decisionBooks.length,
            acceptedCandidateCount: discoverBooks.length + savedBooks.length + decisionBooks.length,
            priorDecisionCount: decisionBooks.length,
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
              muted_authors: [],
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
          });

          const liveData = $state({ value: buildReaderData() });
          let activeMount: Record<string, unknown> | null = null;

          function mountReader(view: "discover" | "saved" | "decisions" = "discover") {
            const mountUrl = "http://bookward.test/?view=" + view;
            const target = document.getElementById("app")!;
            if (activeMount) {
              unmount(activeMount);
              activeMount = null;
            }
            target.innerHTML = "";
            liveData.value = buildReaderData();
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
            __getMutedAuthors: () => liveData.value.profile.muted_authors,
          });
        `,
      },
    });

    session = await CdpBrowserSession.launch(
      { width: 1280, height: 900 },
      {
        onRequest: async (req) => {
          if (req.url.pathname === "/api/recommendations") {
            const status = req.url.searchParams.get("status") ?? "";
            const source =
              status === "decisions" ||
              status === "rejected" ||
              status === "maybe_later" ||
              status === "dnf"
                ? decisionBooks
                : discoverBooks;
            const items = filterFixtureBooks(source, req.url.searchParams);
            return {
              status: 200,
              body: JSON.stringify({ items, has_more: false }),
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

  it("starts collapsed by default and hides mixer when a book has fewer than two selectable traits", async () => {
    await mountView("discover");
    await openBookDetails(101);
    const initialState = await session.evaluate<{
      present: boolean;
      expanded: string | null;
      panelVisible: boolean;
    }>(`({
      present: Boolean(document.querySelector('[data-book-trait-mixer="101"]')),
      expanded: document.querySelector('[data-book-trait-mixer="101"] [data-trait-mixer-toggle]')?.getAttribute('aria-expanded') ?? null,
      panelVisible: Boolean(document.querySelector('[data-book-trait-mixer="101"] [data-trait-mixer-panel]')),
    })`);
    expect(initialState).toEqual({
      present: true,
      expanded: "false",
      panelVisible: false,
    });

    await session.evaluate(`document.querySelector('[data-book-details-close]').click()`);
    await waitForCondition(
      `document.querySelector('[data-book-details]') === null`,
      "BookDetailsModal closed for 101",
    );

    await openBookDetails(103);
    const sparsePresent = await session.evaluate<boolean>(
      `Boolean(document.querySelector('[data-book-trait-mixer="103"]'))`,
    );
    expect(sparsePresent).toBe(false);
  });

  it("combines multiple traits plus transient author exclusion on Discover, syncs URL, and allows removing the exclusion chip", async () => {
    await mountView("discover");
    await openBookDetails(101);

    // Expand mixer
    await session.evaluate(`document.querySelector('[data-trait-mixer-toggle]').click()`);
    await waitForCondition(
      `document.querySelector('[data-trait-mixer-panel]') !== null`,
      "Trait mixer expanded",
    );

    // Toggle dark mood, fast pace, setting place (Venice then replaced by London), Victorian era, and exclude author
    await session.evaluate(`(() => {
      const clickChip = (label) => {
        const btn = document.querySelector('[data-trait-mixer-panel] button[aria-label="' + label + '"]');
        if (!(btn instanceof HTMLButtonElement)) throw new Error("Missing chip: " + label);
        btn.click();
      };
      clickChip("Mood: Dark");
      clickChip("Pace: Fast pace");
      clickChip("Setting place: Venice");
      clickChip("Setting place: London");
      clickChip("Setting period: Victorian era");
      const excludeCb = document.querySelector('[data-trait-mixer-exclude-author]');
      if (!(excludeCb instanceof HTMLInputElement)) throw new Error("Missing exclude author checkbox");
      excludeCb.click();
    })()`);

    // Modal stays open while toggling traits; single-select setting place replaced Venice with London
    const toggleCheck = await session.evaluate<{
      modalOpen: boolean;
      venicePressed: string | null;
      londonPressed: string | null;
      darkPressed: string | null;
      applyText: string;
    }>(`({
      modalOpen: Boolean(document.querySelector('[data-book-details="101"]')),
      venicePressed: document.querySelector('[data-trait-mixer-panel] button[aria-label="Setting place: Venice"]')?.getAttribute('aria-pressed') ?? null,
      londonPressed: document.querySelector('[data-trait-mixer-panel] button[aria-label="Setting place: London"]')?.getAttribute('aria-pressed') ?? null,
      darkPressed: document.querySelector('[data-trait-mixer-panel] button[aria-label="Mood: Dark"]')?.getAttribute('aria-pressed') ?? null,
      applyText: document.querySelector('[data-trait-mixer-apply]')?.textContent?.trim() ?? "",
    })`);
    expect(toggleCheck).toEqual({
      modalOpen: true,
      venicePressed: "false",
      londonPressed: "true",
      darkPressed: "true",
      applyText: "Apply 5 filters to Discover",
    });

    // Apply once
    await session.evaluate(`document.querySelector('[data-trait-mixer-apply]').click()`);
    await waitForCondition(
      `document.querySelector('[data-book-details]') === null`,
      "BookDetailsModal closed after applying traits",
    );

    // Discover filters to book 102 only (101 excluded by transient author exclusion)
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 1 && document.querySelector('article[data-book-card="102"]') !== null`,
      "Discover shows only Clockwork Fog (102) with Elena Rostova excluded",
    );
    expect(await visibleCardIds()).toEqual([102]);

    // Check URL parameters, removable chip, status announcement, and untouched muted_authors
    const postApply = await session.evaluate<{
      href: string;
      chipText: string;
      statusText: string;
      mutedCount: number;
    }>(`({
      href: window.location.href,
      chipText: document.querySelector('[data-excluded-author-chip]')?.textContent?.trim() ?? "",
      statusText: Array.from(document.querySelectorAll('[role="status"]')).map((el) => el.textContent?.trim() ?? "").join(" | "),
      mutedCount: window.__getMutedAuthors().length,
    })`);
    const parsedUrl = new URL(postApply.href);
    expect(parsedUrl.searchParams.getAll("mood")).toEqual(["dark"]);
    expect(parsedUrl.searchParams.get("pace")).toBe("fast");
    expect(parsedUrl.searchParams.get("setting_place")).toBe("London");
    expect(parsedUrl.searchParams.get("setting_period")).toBe("Victorian era");
    expect(postApply.chipText).toBe("Elena Rostova");
    expect(postApply.statusText).toContain("Applied 5 filters to Discover.");
    expect(postApply.mutedCount).toBe(0);

    // Saved views cannot store the exclusion, so saving explains why instead.
    await session.evaluate(`document.querySelector('[data-open-save-view-btn]').click()`);
    await waitForCondition(
      `document.body.textContent.includes("Remove the excluded author before saving this view")`,
      "Saving is blocked while an author is excluded",
    );

    // Clicking the removable excluded-author chip restores Elena Rostova's matching book (101)
    await session.evaluate(`document.querySelector('[data-excluded-author-chip]').click()`);
    await waitForCondition(
      `document.querySelector('[data-excluded-author-chip]') === null && document.querySelectorAll('article[data-book-card]').length === 2`,
      "Removing excluded-author chip restores book 101",
    );
    expect(await visibleCardIds()).toEqual([101, 102]);
  });

  it("narrows Shortlist using genre, length bucket, original language, and transient author exclusion", async () => {
    await mountView("saved");
    await openBookDetails(201);

    await session.evaluate(`document.querySelector('[data-trait-mixer-toggle]').click()`);
    await waitForCondition(
      `document.querySelector('[data-trait-mixer-panel]') !== null`,
      "Trait mixer expanded on Shortlist",
    );

    await session.evaluate(`(() => {
      const clickChip = (label) => {
        const btn = document.querySelector('[data-trait-mixer-panel] button[aria-label="' + label + '"]');
        if (!(btn instanceof HTMLButtonElement)) throw new Error("Missing chip: " + label);
        btn.click();
      };
      clickChip("Genre: Literary Fiction");
      clickChip("Length: Long (500+ pages)");
      clickChip("Original language: Portuguese");
      document.querySelector('[data-trait-mixer-exclude-author]').click();
    })()`);

    await session.evaluate(`document.querySelector('[data-trait-mixer-apply]').click()`);
    await waitForCondition(
      `document.querySelector('[data-book-details]') === null`,
      "BookDetailsModal closed on Shortlist",
    );
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 1 && document.querySelector('article[data-book-card="202"]') !== null`,
      "Shortlist filtered to Tagus Bridge (202)",
    );
    expect(await visibleCardIds()).toEqual([202]);

    const shortlistUrl = new URL(await session.evaluate<string>(`window.location.href`));
    expect(shortlistUrl.searchParams.get("view")).toBe("saved");
    expect(shortlistUrl.searchParams.get("genre")).toBe("Literary Fiction");
    expect(shortlistUrl.searchParams.get("length")).toBe("long");
    expect(shortlistUrl.searchParams.get("original_language")).toBe("Portuguese");

    // Switching tabs resets transient author exclusion cleanly
    await session.evaluate(`(() => {
      const discoverBtn = Array.from(document.querySelectorAll('nav button')).find((b) => b.textContent?.includes('Discover'));
      if (!(discoverBtn instanceof HTMLButtonElement)) throw new Error('Missing Discover nav button');
      discoverBtn.click();
    })()`);
    await waitForCondition(
      `new URL(window.location.href).searchParams.get("view") !== "saved"`,
      "Switched away from Shortlist",
    );
    await session.evaluate(`(() => {
      const shortlistBtn = Array.from(document.querySelectorAll('nav button')).find((b) => b.textContent?.includes('Shortlist'));
      if (!(shortlistBtn instanceof HTMLButtonElement)) throw new Error('Missing Shortlist nav button');
      shortlistBtn.click();
    })()`);
    await waitForCondition(
      `new URL(window.location.href).searchParams.get("view") === "saved"`,
      "Switched back to Shortlist",
    );
    const excludedChipAfterTabSwitch = await session.evaluate<boolean>(
      `document.querySelector('[data-excluded-author-chip]') !== null`,
    );
    expect(excludedChipAfterTabSwitch).toBe(false);
  });

  it("pivots from Decisions into Discover with era and setting place active", async () => {
    await mountView("decisions");
    await openBookDetails(301);

    await session.evaluate(`document.querySelector('[data-trait-mixer-toggle]').click()`);
    await waitForCondition(
      `document.querySelector('[data-trait-mixer-panel]') !== null`,
      "Trait mixer expanded on Decisions",
    );

    await session.evaluate(`(() => {
      const clickChip = (label) => {
        const btn = document.querySelector('[data-trait-mixer-panel] button[aria-label="' + label + '"]');
        if (!(btn instanceof HTMLButtonElement)) throw new Error("Missing chip: " + label);
        btn.click();
      };
      clickChip("Publication era: 1990s");
      clickChip("Setting place: London");
    })()`);

    await session.evaluate(`document.querySelector('[data-trait-mixer-apply]').click()`);
    await waitForCondition(
      `document.querySelector('[data-book-details]') === null`,
      "BookDetailsModal closed on Decisions",
    );
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 2 && document.querySelector('article[data-book-card="101"]') !== null && document.querySelector('article[data-book-card="102"]') !== null`,
      "Switched to Discover and filtered to 1990s London books (101, 102)",
    );
    expect(await visibleCardIds()).toEqual([101, 102]);

    const discoverUrl = new URL(await session.evaluate<string>(`window.location.href`));
    expect(discoverUrl.searchParams.get("published_after")).toBe("1990");
    expect(discoverUrl.searchParams.get("published_before")).toBe("1999");
    expect(discoverUrl.searchParams.get("setting_place")).toBe("London");
  });
});
