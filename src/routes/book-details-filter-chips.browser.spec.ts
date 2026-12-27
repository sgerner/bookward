import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("BookDetailsModal bookFacts filter chips close modal and apply filters", () => {
  let session: CdpBrowserSession;

  type FixtureBook = {
    id: number;
    title: string;
    author: string;
    narrator: string;
    translator: string;
    setting_places: string[];
    setting_periods: string[];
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
    facts: {
      author: string;
      narrator: string;
      translator: string;
      setting_places: string[];
      setting_periods: string[];
    },
  ): FixtureBook => ({
    id,
    title,
    author: facts.author,
    narrator: facts.narrator,
    translator: facts.translator,
    setting_places: facts.setting_places,
    setting_periods: facts.setting_periods,
    synopsis: `Synopsis for ${title}`,
    cover_url: "",
    source_url: `https://books.example/${id}`,
    source_id: 7,
    source_name: "Speculative Review",
    source_enabled: true,
    quality_status: "accepted",
    published_on: "2026-04-01",
    published_kind: "published",
    genres: ["Literary Fiction"],
    series_label: null,
    score: 93,
    metadata_confidence: 0.95,
    explanation: ["Matches reader taste"],
    reason: "Matches reader taste",
    status,
    recommendation_run_id: status === "recommended" ? "run-facts-1" : "",
  });

  const discoverBooks: FixtureBook[] = [
    makeBook(101, "The Glass Harbor", "recommended", {
      author: "Elena Rostova",
      narrator: "Moira Quirk & Bartholomew Featherstonehaugh-Worthington",
      translator: "Ken Liu",
      setting_places: ["Venice"],
      setting_periods: ["19th century"],
    }),
    makeBook(102, "The Iron Orchard", "recommended", {
      author: "Haruki Sato",
      narrator: "Steven Pacey",
      translator: "Emily Wilson",
      setting_places: ["Kyoto"],
      setting_periods: ["17th century"],
    }),
  ];

  const savedBooks: FixtureBook[] = [
    makeBook(201, "Amber Cartography", "saved", {
      author: "Clara Mendes",
      narrator: "Adjoa Andoh",
      translator: "Natasha Wimmer",
      setting_places: ["Lisbon"],
      setting_periods: ["1920s"],
    }),
    makeBook(202, "Silver Meridian", "saved", {
      author: "Tariq Mansour",
      narrator: "Kobna Holdbrook-Smith",
      translator: "Gregory Rabassa",
      setting_places: ["Cairo"],
      setting_periods: ["1970s"],
    }),
  ];

  const decisionBooks: FixtureBook[] = [
    makeBook(301, "Cinder Almanac", "rejected", {
      author: "Giulia Conti",
      narrator: "Robin Miles",
      translator: "Ann Goldstein",
      setting_places: ["Naples"],
      setting_periods: ["1950s"],
    }),
    makeBook(302, "Velvet Compass", "rejected", {
      author: "Tomas Novak",
      narrator: "Jefferson Mays",
      translator: "Frank Wynne",
      setting_places: ["Prague"],
      setting_periods: ["1980s"],
    }),
  ];

  function filterFixtureBooks(books: FixtureBook[], searchParams: URLSearchParams): FixtureBook[] {
    const query = (searchParams.get("q") ?? searchParams.get("search") ?? "").trim().toLowerCase();
    const place = (searchParams.get("setting_place") ?? "").trim().toLowerCase();
    const period = (searchParams.get("setting_period") ?? "").trim().toLowerCase();
    return books.filter((book) => {
      if (query) {
        const haystack = `${book.title} ${book.author} ${book.narrator} ${book.translator}`.toLowerCase();
        if (!haystack.includes(query)) return false;
      }
      if (place && !book.setting_places.some((p) => p.toLowerCase() === place)) {
        return false;
      }
      if (period && !book.setting_periods.some((p) => p.toLowerCase() === period)) {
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
    await session.evaluate(
      `window.__mountReader(${JSON.stringify(view)})`,
    );
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 2`,
      `two cards rendered in ${view}`,
    );
  }

  // Holds back one person's summary so a later one can overtake it.
  let slowPerson = "";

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
      entryFile: "src/routes/__virtual_book_facts_chips_entry.svelte.ts",
      includeTailwindAndLayoutCss: true,
      files: {
        "src/routes/__virtual_book_facts_chips_entry.svelte.ts": `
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
              profile_id: "profile-book-facts-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-facts-1",
            books: [...discoverBooks, ...savedBooks],
            recommendations_has_more: false,
            recommendation_genres: ["Literary Fiction"],
            decisions: [...decisionBooks],
            decisions_has_more: false,
            decision_genres: ["Literary Fiction"],
            history: [
              { id: 11, title: "Dune", author: "Frank Herbert", rating: 5, read_at: "2026-01-15" },
            ],
            readCount: 1,
            shortlistCount: savedBooks.length,
            candidateCount: 6,
            acceptedCandidateCount: 6,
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
          });
        `,
      },
    });

    session = await CdpBrowserSession.launch(
      { width: 390, height: 844 },
      {
        onRequest: async (req) => {
          if (req.url.pathname === "/api/authors/summary") {
            const name = req.url.searchParams.get("author") ?? "";
            if (name === slowPerson) {
              await new Promise((resolve) => setTimeout(resolve, 800));
            }
            return {
              status: 200,
              body: JSON.stringify({
                display_name: name,
                canonical_key: name.toLowerCase(),
                followed: false,
                muted: false,
                note: "",
                note_updated_at: null,
                read_count: 1,
                average_rating: 4.5,
                upcoming_count: 0,
                counts: { read: 0, shortlist: 0, discover: 0, past_decisions: 0 },
                read: [],
                shortlist: [],
                discover: [],
                past_decisions: [],
              }),
            };
          }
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

  const chip = (name: string) =>
    `document.querySelector('[data-book-details="101"] [aria-label="View narrator profile for ${name}"]')`;
  const FIRST = "Moira Quirk";
  const SECOND = "Bartholomew Featherstonehaugh-Worthington";
  const profile = `document.querySelector('[data-author-backlist-modal="narrator"]')`;
  const heading = `document.querySelector('#author-backlist-modal-title')?.textContent.trim()`;

  it("gives each narrator a chip, traps focus, and closes only the profile on Escape", async () => {
    await mountView("discover");
    const trigger = `document.querySelector('article[data-book-card="101"] [data-card-action="details"]')`;
    await session.evaluate(`${trigger}.focus()`);
    await openBookDetails(101);
    await session.evaluate(`${chip(SECOND)}.focus()`);
    await session.pressKey("Enter");
    await waitForCondition(`${heading} === "${SECOND}" && ${profile}.querySelector('[data-author-modal-note-edit]') !== null`, "second narrator's profile");

    for (const shiftKey of [false, true]) {
      for (let step = 0; step < 12; step += 1) {
        await session.pressKey("Tab", { shiftKey });
        expect(
          await session.evaluate(`${profile}.closest('dialog').contains(document.activeElement)`),
        ).toBe(true);
      }
    }

    await session.pressKey("Escape");
    await waitForCondition(`${profile} === null && document.activeElement === ${chip(SECOND)}`, "focus back on the chip");
    expect(await session.evaluate(`document.querySelector('[data-book-details="101"]') !== null`)).toBe(true);

    await session.pressKey("Escape");
    await waitForCondition(`document.querySelector('dialog[open]') === null && document.activeElement === ${trigger}`, "focus back on the card");
  });

  it("never shows the previous person while switching quickly", async () => {
    await mountView("discover");
    await openBookDetails(101);
    await session.evaluate(`${chip(FIRST)}.click()`);
    await waitForCondition(`${heading} === "${FIRST}" && ${profile}.querySelector('[data-author-modal-note-edit]') !== null`, "first loaded");

    // Reopen for someone else before the first dialog has faded out. Headless
    // Chromium asks for reduced motion, which would skip the fade.
    await session.send("Emulation.setEmulatedMedia", {
      features: [{ name: "prefers-reduced-motion", value: "no-preference" }],
    });
    slowPerson = SECOND;
    const during = await session.evaluate<string>(`(async () => {
      ${profile}.querySelector('[data-author-modal-close]').click();
      await new Promise((resolve) => setTimeout(resolve, 20));
      ${chip(SECOND)}.click();
      await new Promise((resolve) => setTimeout(resolve, 200));
      return ${profile}.textContent;
    })()`);
    slowPerson = "";
    await session.send("Emulation.setEmulatedMedia", { features: [] });
    expect(during).toContain(SECOND);
    expect(during).not.toContain(FIRST);
    await waitForCondition(`${profile}.querySelector('[data-author-modal-note-edit]') !== null`, "second loaded");
  });

  it("fits a 320px screen", async () => {
    await session.setViewport(320, 640);
    // Without this the emulated phone lays the page out 980px wide.
    await session.evaluate(`document.head.insertAdjacentHTML("beforeend", '<meta name="viewport" content="width=device-width, initial-scale=1">')`);
    try {
      await waitForCondition(`innerWidth === 320`, "320px layout");
      await mountView("discover");
      await openBookDetails(101);
      const fits = (selector: string) =>
        session.evaluate<boolean>(`(() => {
          const dialog = document.querySelector('${selector}').closest('dialog');
          const box = dialog.getBoundingClientRect();
          return box.left >= 0 && box.right <= 320 && dialog.scrollWidth <= dialog.clientWidth;
        })()`);
      expect(await fits('[data-book-details="101"]')).toBe(true);
      await session.evaluate(`${chip(SECOND)}.click()`);
      await waitForCondition(`${profile}?.querySelector('[data-author-modal-note-edit]') != null`, "loaded");
      await new Promise((resolve) => setTimeout(resolve, 300));
      expect(await fits('[data-author-backlist-modal="narrator"]')).toBe(true);
    } finally {
      await session.setViewport(390, 844);
    }
  });

  it("returns focus to the card after filtering from a contributor profile opened in Book Details", async () => {
    await mountView("discover");
    const trigger = `document.querySelector('article[data-book-card="101"] [data-card-action="details"]')`;
    await session.evaluate(`${trigger}.focus()`);
    await openBookDetails(101);
    await session.evaluate(`document.querySelector('[data-book-details="101"] [data-contributor-chip="narrator"]').click()`);
    await waitForCondition(
      `document.querySelector('[data-author-modal-filter-tab]') !== null`,
      "Narrator ContributorProfileModal opened",
    );
    await session.evaluate(`document.querySelector('[data-author-modal-filter-tab]').click()`);
    await waitForCondition(
      `document.querySelector('dialog[open]') === null`,
      "Both dialogs closed",
    );
    await waitForCondition(
      `document.activeElement === ${trigger}`,
      "Focus returned to the card",
    );
  });

  it("opens contributor modal from narrator/translator chips and filters Discover when using modal filter or setting chips", async () => {
    // 1. Narrator chip opens ContributorProfileModal, and Filter current tab filters Discover
    await mountView("discover");
    await openBookDetails(101);
    await session.evaluate(`document.querySelector('[data-book-details="101"] [data-contributor-chip="narrator"]').click()`);
    await waitForCondition(
      `document.querySelector('[data-author-backlist-modal="narrator"] [data-author-modal-filter-tab]') !== null`,
      "Narrator ContributorProfileModal opened on Discover",
    );
    await session.evaluate(`document.querySelector('[data-author-modal-filter-tab]').click()`);
    await waitForCondition(
      `document.querySelector('[data-book-details]') === null`,
      "BookDetailsModal closed after narrator modal filter on Discover",
    );
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 1`,
      "Discover filtered to 1 card after narrator modal filter",
    );
    expect(await visibleCardIds()).toEqual([101]);

    // 2. Translator chip opens ContributorProfileModal, and Filter current tab filters Discover
    await mountView("discover");
    await openBookDetails(101);
    await session.evaluate(`document.querySelector('[data-book-details="101"] [data-contributor-chip="translator"]').click()`);
    await waitForCondition(
      `document.querySelector('[data-author-backlist-modal="translator"] [data-author-modal-filter-tab]') !== null`,
      "Translator ContributorProfileModal opened on Discover",
    );
    await session.evaluate(`document.querySelector('[data-author-modal-filter-tab]').click()`);
    await waitForCondition(
      `document.querySelector('[data-book-details]') === null`,
      "BookDetailsModal closed after translator modal filter on Discover",
    );
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 1`,
      "Discover filtered to 1 card after translator modal filter",
    );
    expect(await visibleCardIds()).toEqual([101]);

    // 3. Setting place chip (apply, then reopen and toggle off)
    await mountView("discover");
    await openBookDetails(101);
    await session.evaluate(`document.querySelector('[data-book-details="101"] [data-book-setting-place-badge="101"]').click()`);
    await waitForCondition(
      `document.querySelector('[data-book-details]') === null`,
      "BookDetailsModal closed after setting place click on Discover",
    );
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 1`,
      "Discover filtered to 1 card after setting place click",
    );
    expect(await visibleCardIds()).toEqual([101]);

    await openBookDetails(101);
    await session.evaluate(`document.querySelector('[data-book-details="101"] [data-book-setting-place-badge="101"]').click()`);
    await waitForCondition(
      `document.querySelector('[data-book-details]') === null`,
      "BookDetailsModal closed after toggling setting place off on Discover",
    );
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 2`,
      "Discover restored to 2 cards after toggling setting place off",
    );
    expect(await visibleCardIds()).toEqual([101, 102]);

    // 4. Setting period chip
    await mountView("discover");
    await openBookDetails(101);
    await session.evaluate(`document.querySelector('[data-book-details="101"] [data-book-setting-period-badge="101"]').click()`);
    await waitForCondition(
      `document.querySelector('[data-book-details]') === null`,
      "BookDetailsModal closed after setting period click on Discover",
    );
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 1`,
      "Discover filtered to 1 card after setting period click",
    );
    expect(await visibleCardIds()).toEqual([101]);
  });

  it("opens contributor modal from narrator/translator chips and filters Shortlist via modal or setting chips", async () => {
    const contributorSelectors = [
      { name: "narrator", role: "narrator", selector: '[data-book-details="201"] [data-contributor-chip="narrator"]' },
      { name: "translator", role: "translator", selector: '[data-book-details="201"] [data-contributor-chip="translator"]' },
    ];

    for (const { name, role, selector } of contributorSelectors) {
      await mountView("saved");
      await openBookDetails(201);
      await session.evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
      await waitForCondition(
        `document.querySelector('[data-author-backlist-modal="${role}"] [data-author-modal-filter-tab]') !== null`,
        `ContributorProfileModal opened for ${name} on Shortlist`,
      );
      await session.evaluate(`document.querySelector('[data-author-modal-filter-tab]').click()`);
      await waitForCondition(
        `document.querySelector('[data-book-details]') === null`,
        `BookDetailsModal closed after ${name} modal filter on Shortlist`,
      );
      await waitForCondition(
        `document.querySelectorAll('article[data-book-card]').length === 1`,
        `Shortlist filtered to 1 card after ${name} modal filter`,
      );
      expect(await visibleCardIds()).toEqual([201]);
    }

    const settingSelectors = [
      { name: "setting place", selector: '[data-book-details="201"] [data-book-setting-place-badge="201"]' },
      { name: "setting period", selector: '[data-book-details="201"] [data-book-setting-period-badge="201"]' },
    ];

    for (const { name, selector } of settingSelectors) {
      await mountView("saved");
      await openBookDetails(201);
      await session.evaluate(`document.querySelector(${JSON.stringify(selector)}).click()`);
      await waitForCondition(
        `document.querySelector('[data-book-details]') === null`,
        `BookDetailsModal closed after ${name} click on Shortlist`,
      );
      await waitForCondition(
        `document.querySelectorAll('article[data-book-card]').length === 1`,
        `Shortlist filtered to 1 card after ${name} click`,
      );
      expect(await visibleCardIds()).toEqual([201]);
    }
  });

  it("opens contributor modal from narrator and translator chips on Decisions and filters via modal", async () => {
    // Verify setting badges remain read-only spans on Decisions
    await mountView("decisions");
    await openBookDetails(301);
    const settingTagNames = await session.evaluate<{ place: string; period: string }>(`({
      place: document.querySelector('[data-book-details="301"] [data-book-setting-place-badge="301"]')?.tagName ?? "",
      period: document.querySelector('[data-book-details="301"] [data-book-setting-period-badge="301"]')?.tagName ?? "",
    })`);
    expect(settingTagNames).toEqual({ place: "SPAN", period: "SPAN" });

    // 1. Narrator chip
    await session.evaluate(`document.querySelector('[data-book-details="301"] [data-contributor-chip="narrator"]').click()`);
    await waitForCondition(
      `document.querySelector('[data-author-backlist-modal="narrator"] [data-author-modal-filter-tab]') !== null`,
      "Narrator ContributorProfileModal opened on Decisions",
    );
    await session.evaluate(`document.querySelector('[data-author-modal-filter-tab]').click()`);
    await waitForCondition(
      `document.querySelector('[data-book-details]') === null`,
      "BookDetailsModal closed after narrator modal filter on Decisions",
    );
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 1`,
      "Decisions filtered to 1 card after narrator modal filter",
    );
    expect(await visibleCardIds()).toEqual([301]);

    // 2. Translator chip
    await mountView("decisions");
    await openBookDetails(301);
    await session.evaluate(`document.querySelector('[data-book-details="301"] [data-contributor-chip="translator"]').click()`);
    await waitForCondition(
      `document.querySelector('[data-author-backlist-modal="translator"] [data-author-modal-filter-tab]') !== null`,
      "Translator ContributorProfileModal opened on Decisions",
    );
    await session.evaluate(`document.querySelector('[data-author-modal-filter-tab]').click()`);
    await waitForCondition(
      `document.querySelector('[data-book-details]') === null`,
      "BookDetailsModal closed after translator modal filter on Decisions",
    );
    await waitForCondition(
      `document.querySelectorAll('article[data-book-card]').length === 1`,
      "Decisions filtered to 1 card after translator modal filter",
    );
    expect(await visibleCardIds()).toEqual([301]);
  });
});
