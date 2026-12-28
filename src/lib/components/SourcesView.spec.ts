import { describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";
import SourcesView from "./reader/SourcesView.svelte";
import type { FormState, PageProfile, PageSource, ReaderPageData } from "./reader/types.js";

vi.mock("$app/forms", () => ({
  enhance: vi.fn(),
}));

const baseProfile: PageProfile = {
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
  nyt_api_key_set: false,
  librarr_url: "",
  librarr_api_key_set: false,
  librarr_media_type: "ebook",
  source_sync_interval_hours: 24,
  digest: {
    enabled: false,
    channels: [],
    day: 5,
    time: "14:00",
    timezone: "UTC",
    minimum_score: 60,
    maximum_books: 5,
    only_new: true,
    app_url: "",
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
  llm_rerank: {
    enabled: false,
    pairwise_enabled: false,
    mode: "",
    provider: "",
    api_url: "",
    api_key_set: false,
    model: "",
    last_status: "",
    last_error: "",
    last_attempt_at: "",
    last_success_at: "",
    cooldown_until: "",
  },
  api_tokens: [],
  unreadable_secrets: [],
};

const sampleSource: PageSource = {
  id: 17,
  name: "Speculative & Weird Weekly",
  label: "Speculative & Weird Weekly",
  url: "https://weird.example/feed.xml",
  enabled: 1,
  kind: "web",
  is_default: 0,
  is_custom: true,
  lifecycle: "permanent",
  filters: { include_genres: ["Fantasy"], exclude_genres: [] },
  last_status: "ok:8",
  last_scanned_at: "2026-04-12T10:30:00Z",
  last_attempted_at: "2026-04-12T10:30:00Z",
};

const createReaderData = (sources: PageSource[]): ReaderPageData =>
  ({
    user: {
      user_id: "user-1",
      profile_id: "profile-1",
      username: "reader",
      display_name: "Reader",
      role: "admin",
    },
    books: [],
    decisions: [],
    history: [],
    readCount: 4,
    sources,
    profile: baseProfile,
  }) as unknown as ReaderPageData;

const renderSourcesView = (
  formState: FormState,
  sources: PageSource[] = [sampleSource],
  profile: PageProfile = baseProfile,
) =>
  render(SourcesView, {
    props: {
      data: createReaderData(sources),
      sources,
      profile,
      formState,
      activeView: "sources",
      defaultSourceEnabled: true,
      activeSourceCount: 2,
      sourceEnabled: (source) => Boolean(source.enabled),
      optimisticDefaultToggle: () => ({ commit: () => {}, rollback: () => {} }),
      optimisticSourceToggle: () => ({ commit: () => {}, rollback: () => {} }),
      setPending: () => () => {},
      withPending: () => {},
      isPending: () => false,
      announceActionError: () => {},
      onSourceEditSuccess: () => {},
      motionDuration: () => 0,
      motionDelay: () => 0,
    },
  });

describe("SourcesView filter match preview & single-submit URL form", () => {
  it("renders matched book counts followed by up to five sample titles and authors", () => {
    const { body } = renderSourcesView({
      message: "Preview matched 6 of 10 books.",
      sourcePreview: {
        id: 17,
        url: "https://weird.example/feed.xml",
        count: 6,
        rawCount: 10,
        untaggedCount: 0,
        includeGenres: "Fantasy",
        excludeGenres: "",
        sample: [
          { title: "Piranesi", author: "Susanna Clarke" },
          { title: "The Spear Cuts Through Water", author: "Simon Jimenez" },
          { title: "The Saint of Bright Doors", author: "Vajra Chandrasekera" },
          { title: "Ambergris", author: "Jeff VanderMeer" },
          { title: "Untitled Chapbook", author: "" },
          { title: "Overflow Book Six", author: "Hidden Author" },
        ],
      },
    });

    expect(body).toContain("6 of 10 matched.");
    expect(body).toContain("Piranesi");
    expect(body).toContain("Susanna Clarke");
    expect(body).toContain("The Spear Cuts Through Water");
    expect(body).toContain("Simon Jimenez");
    expect(body).toContain("The Saint of Bright Doors");
    expect(body).toContain("Ambergris");
    expect(body).toContain("Untitled Chapbook");
    expect(body).not.toContain("Overflow Book Six");
    expect(body).not.toContain("Hidden Author");
  });

  it("keeps the Web URL source form as a single-submit flow without feed chooser steps", () => {
    const { body } = renderSourcesView({
      error: true,
      message: "0 of 4 books in this feed matched these filters. Confirm to save anyway.",
      sourceZeroMatchConfirm: {
        label: "",
        url: "https://magazine.example/",
        lifecycle: "permanent",
        includeGenres: "Fantasy",
        excludeGenres: "",
        rawCount: 4,
      },
    });

    const sourceFormMatches = body.match(/action="\?\/source"/g) ?? [];
    expect(sourceFormMatches).toHaveLength(1);
    expect(body).toContain("Add source");
    expect(body).not.toContain("Choose feed");
    expect(body).not.toContain("Select feed");
  });

  it("renders Check a book catalog search picker and enriched candidate detail panel with actions", () => {
    const { body } = render(SourcesView, {
      props: {
        data: createReaderData([sampleSource]),
        sources: [sampleSource],
        profile: { ...baseProfile, librar_connected: 1 },
        formState: {
          message: "Dune: Mixed fit (48%).",
          bookSearch: {
            query: "Dune",
            results: [
              {
                title: "Dune",
                author: "Frank Herbert",
                description: "Set on the desert planet Arrakis.",
                cover_url: "https://covers.openlibrary.org/b/id/123456-M.jpg",
                genres: ["science fiction", "space opera"],
                release_date: "1965-01-01",
                date_kind: "year",
                publish_year: 1965,
                isbn13: "9780441172719",
                isbn10: "0441172717",
                provider: "openlibrary",
                provider_id: "/works/OL893415W",
                library_status: "read",
                library_rating: 5,
                candidate_id: 42,
              },
              {
                title: "Dune Messiah",
                author: "Frank Herbert",
                description: "Twelve years after Paul Atreides became Emperor.",
                cover_url: "",
                genres: ["science fiction"],
                release_date: "1969-01-01",
                date_kind: "year",
                publish_year: 1969,
                isbn13: "9780593098233",
                isbn10: "",
                provider: "openlibrary",
                provider_id: "/works/OL893416W",
                library_status: "saved",
                library_rating: null,
                candidate_id: 43,
              },
            ],
          },
          bookCheck: {
            candidate_id: 42,
            candidate_status: "checked",
            title: "Dune",
            author: "Frank Herbert",
            description: "Set on the desert planet Arrakis.",
            cover_url: "https://covers.openlibrary.org/b/id/123456-M.jpg",
            genres: ["science fiction", "space opera"],
            release_date: "1965-01-01",
            date_kind: "year",
            isbn13: "9780441172719",
            isbn10: "0441172717",
            score: 48.0,
            verdict: "Mixed fit",
            explanation: ["Shares science fiction themes with your read history."],
            has_reads: true,
            library_status: "read",
            library_rating: 5,
          },
        },
        activeView: "sources",
        defaultSourceEnabled: true,
        activeSourceCount: 1,
        sourceEnabled: (source) => source.enabled === 1,
        optimisticDefaultToggle: () => ({ commit: () => {}, rollback: () => {} }),
        optimisticSourceToggle: () => ({ commit: () => {}, rollback: () => {} }),
        setPending: () => () => {},
        withPending: () => {},
        isPending: () => false,
        announceActionError: () => {},
        onSourceEditSuccess: () => {},
        librarrConnected: true,
        onOpenMarkRead: () => {},
        onOpenLibrarrSearch: () => {},
        motionDuration: () => 0,
        motionDelay: () => 0,
      },
    });

    expect(body).toContain('action="?/searchBook"');
    expect(body).toContain("Title, author, or ISBN");
    expect(body).toContain("Search catalog");
    expect(body).toContain("Catalog matches (2)");
    expect(body).toContain("1965");
    expect(body).toContain('data-library-status="read"');
    expect(body).toContain("Already read · 5/5");
    expect(body).toContain('data-library-status="saved"');
    expect(body).toContain("Saved to shortlist");
    expect(body).toContain('data-book-check-detail="42"');
    expect(body).toContain("Set on the desert planet Arrakis.");
    expect(body).toContain("space opera");
    expect(body).toContain('action="?/decide"');
    expect(body).toContain('data-check-action="shortlist"');
    expect(body).toContain('data-check-action="mark-read"');
    expect(body).toContain('data-check-action="librarr"');
    expect(body).toContain('data-check-action="view-history"');
    expect(body).toContain("View in History");
    expect(body).toContain("Request in Librarr");
    expect(body).toContain("48 · Mixed fit");
    expect(body).not.toContain("48%");
  });

  it("renders library status badges for shelved, shortlisted, and dismissed books", () => {
    const cases = [
      ["currently-reading", "Currently reading"],
      ["did-not-finish", "Did not finish"],
      ["to-read", "Want to read"],
      ["saved", "Saved to shortlist"],
      ["imported", "Imported"],
      ["rejected", "Dismissed"],
    ] as const;

    for (const [status, expectedLabel] of cases) {
      const { body } = renderSourcesView({
        bookCheck: {
          candidate_id: 99,
          matched_candidate_id: status === "saved" || status === "imported" || status === "rejected" ? 99 : null,
          candidate_status: status === "saved" || status === "imported" || status === "rejected" ? status : "checked",
          title: "Piranesi",
          author: "Susanna Clarke",
          description: "",
          cover_url: "",
          genres: [],
          score: 72.0,
          verdict: "Good fit",
          explanation: [],
          has_reads: true,
          library_status: status,
          library_rating: null,
        },
      });
      expect(body).toContain(`data-library-status="${status}"`);
      expect(body).toContain(expectedLabel);
      expect(body).toContain("72 · Good fit");
      expect(body).not.toContain("72%");
      if (status === "saved" || status === "imported") {
        expect(body).toContain('data-check-action="view-shortlist"');
        expect(body).toContain("View in Shortlist");
      }
      if (status === "rejected") {
        expect(body).toContain('data-check-action="view-history"');
        expect(body).toContain("View in History");
        expect(body).toContain('href="/?view=decisions&amp;filter=rejected"');
      }
      if (status === "did-not-finish") {
        expect(body).toContain('data-check-action="view-history"');
        expect(body).toContain("View in History");
        expect(body).toContain('href="/?view=decisions&amp;filter=dnf"');
      }
    }
  });

  it("renders View in History links for DNF and Maybe later books including imported DNF without a candidate_id", () => {
    const cases = [
      { status: "did-not-finish" as const, candidateId: 0, filter: "dnf" },
      { status: "dnf" as const, candidateId: 101, filter: "dnf" },
      { status: "maybe_later" as const, candidateId: 102, filter: "waiting" },
    ];

    for (const { status, candidateId, filter } of cases) {
      const { body } = renderSourcesView({
        bookCheck: {
          candidate_id: candidateId,
          matched_candidate_id: candidateId > 0 ? candidateId : null,
          candidate_status: candidateId > 0 ? status : "checked",
          title: "Infinite Jest",
          author: "David Foster Wallace",
          description: "",
          cover_url: "",
          genres: [],
          score: 70.0,
          verdict: "Good fit",
          explanation: [],
          has_reads: true,
          library_status: status,
          library_rating: null,
        },
      });
      expect(body).toContain('data-check-action="view-history"');
      expect(body).toContain("View in History");
      expect(body).toContain(`href="/?view=decisions&amp;filter=${filter}"`);
      if (candidateId === 0) {
        expect(body).not.toContain('data-check-action="shortlist"');
      }
    }
  });

  it("omits numeric score and % on unscored checks and shows Send to Paste a list for unmatched books", () => {
    const { body } = renderSourcesView({
      bookCheck: {
        candidate_id: 105,
        matched_candidate_id: null,
        candidate_status: "checked",
        title: "Dune Messiah",
        author: "Frank Herbert",
        description: "",
        cover_url: "",
        genres: [],
        score: null,
        verdict: "Add read books to personalize",
        explanation: ["Import or mark a few books as read to personalize match scores."],
        has_reads: false,
        library_status: null,
        library_rating: null,
      },
    });

    expect(body).toContain("Add read books to personalize");
    expect(body).not.toContain("0%");
    expect(body).not.toContain("0 ·");
    expect(body).toContain('data-check-action="paste-list"');
    expect(body).toContain("Send to Paste a list");
    expect(body).toContain("Not in your sources yet");
  });
});

describe("SourcesView OPML export scope & filtered bulk pause/resume controls", () => {
  const activeWebSourceTwo: PageSource = {
    ...sampleSource,
    id: 18,
    name: "Locus Forthcoming",
    label: "Locus Forthcoming",
    url: "https://locus.example/rss.xml",
    enabled: 1,
    last_status: "error:timeout",
  };
  const pausedWebSource: PageSource = {
    ...sampleSource,
    id: 19,
    name: "Paused Weird Feed",
    label: "Paused Weird Feed",
    url: "https://paused.example/rss.xml",
    enabled: 0,
  };
  const pastedListSource: PageSource = {
    ...sampleSource,
    id: 20,
    name: "Best of 2026",
    label: "Best of 2026",
    url: "pasted://best-2026",
    kind: "pasted",
    is_custom: false,
    lifecycle: "one_time",
    enabled: 1,
  };

  it("discloses active and paused exportable web feed counts and omitted pasted/demo sources in the OPML panel", () => {
    const { body } = renderSourcesView(
      {
        opmlImport: {
          imported: 2,
          importedPaused: 1,
          duplicates: 0,
          skipped: 0,
          skipReasons: [],
        },
      },
      [sampleSource, activeWebSourceTwo, pausedWebSource, pastedListSource],
    );

    expect(body).toContain("data-opml-export-scope");
    expect(body).toContain(
      "Export includes 2 active and 1 paused custom web feeds with lifecycles and genre filters.",
    );
    expect(body).toContain(
      "Pasted lists (1) and the bundled demo source are omitted from OPML exports.",
    );
    expect(body).toContain('name="overrideMetadata"');
    expect(body).toContain("2 added (1 paused)");
  });

  it("shows contextual bulk Pause/Resume buttons when at least two custom sources are visible and hides them for one source", () => {
    const single = renderSourcesView(null, [sampleSource]);
    expect(single.body).not.toContain("data-bulk-source-actions");
    expect(single.body).not.toContain("Pause all shown");

    const multi = renderSourcesView(
      {
        message: "Paused 2 sources.",
        bulkSourceToggle: { enabled: false, updatedCount: 2 },
      },
      [sampleSource, activeWebSourceTwo, pausedWebSource],
    );
    expect(multi.body).toContain("data-bulk-source-actions");
    expect(multi.body).toContain('action="?/bulkToggleSources"');
    expect(multi.body).toContain("Pause all shown (2)");
    expect(multi.body).toContain("Resume all shown (1)");
    expect(multi.body).toContain('name="sourceIds" value="18,17"');
    expect(multi.body).toContain('name="sourceIds" value="19"');
  });

  it("renders Browse in Discover deep links for enabled sources and default demo source, and omits them for paused sources", () => {
    const { body } = render(SourcesView, {
      props: {
        data: createReaderData([sampleSource, pausedWebSource]),
        sources: [sampleSource, pausedWebSource],
        profile: { ...baseProfile, default_source_id: 1 },
        formState: null,
        activeView: "sources",
        defaultSourceEnabled: true,
        activeSourceCount: 2,
        sourceEnabled: (source) => Boolean(source.enabled),
        optimisticDefaultToggle: () => ({ commit: () => {}, rollback: () => {} }),
        optimisticSourceToggle: () => ({ commit: () => {}, rollback: () => {} }),
        setPending: () => () => {},
        withPending: () => {},
        isPending: () => false,
        announceActionError: () => {},
        onSourceEditSuccess: () => {},
        onBrowseSource: () => {},
        motionDuration: () => 0,
        motionDelay: () => 0,
      },
    });

    expect(body).toContain('href="/?source=17"');
    expect(body).toContain('data-browse-source="17"');
    expect(body).toContain('href="/?source=1"');
    expect(body).toContain('data-browse-source="1"');
    expect(body).toContain("Browse in Discover");
    expect(body).not.toContain('href="/?source=19"');
    expect(body).not.toContain('data-browse-source="19"');
  });
});

describe("SourcesView rating picks", () => {
  it("omits the preview when community ratings are disabled and blocks stale results", () => {
    const profile = { ...baseProfile, community_ratings_enabled: false };
    const browse = renderSourcesView({ ratingPicks: [] }, [], profile);
    expect(browse.body).toContain("Community ratings are disabled");
    expect(browse.body).not.toContain("Preview suggestions");
    const { body } = renderSourcesView(
      { opmlImport: { imported: 0, duplicates: 0, skipped: 0, skipReasons: [] } },
      [],
      profile,
    );
    expect(body).toContain("import-mode-tab-paste");
    expect(body).not.toContain("import-mode-tab-ratings");
  });

  it("reviews titles, authors and flags before allowing any import", () => {
    const { body } = renderSourcesView({
      ratingPicks: [{
        key: "a".repeat(20), title: "Earth & Sky", author: "A. Reader",
        reason: "Linked to “Wind & Water” through community ratings.",
        genres: ["fantasy", "classics"], matched_content_warnings: ["war"],
      }],
    });
    expect(body).toContain('action="?/previewRatingPicks"');
    expect(body).toContain('aria-labelledby="import-mode-tab-ratings"');
    expect(body).toContain("Earth &amp; Sky");
    expect(body).toContain("Linked to “Wind &amp; Water” through community ratings.");
    expect(body).toContain("A. Reader");
    expect(body).toContain("fantasy · classics");
    expect(body).toContain("Flagged for war");
    expect(body).toContain("0 of 1 selected");
    expect(body).toContain('name="ratingBook"');
    expect(body).toContain('name="fromRatings" value="1"');
    expect(body).toMatch(/<button[^>]*disabled[^>]*>[^]*?Import selected books/);
    expect(body).toContain("CC BY-SA 4.0");
  });

  it("offers a way forward for no matches and keeps failures visible in the right tab", () => {
    const empty = renderSourcesView({ ratingPicks: [] }).body;
    expect(empty).toContain("Try rating more books you enjoyed.");
    expect(empty).not.toContain("Import selected books");
    const failure = renderSourcesView({
      ratingPicksError: true, error: true, message: "Your suggestions changed.",
    }).body;
    expect(failure).toContain("Your suggestions changed.");
    expect(failure).toContain('action="?/previewRatingPicks"');
  });
});

describe("SourcesView pasted list import banners", () => {
  it("renders a green success banner without skipped-line disclosure on clean imports", () => {
    const { body } = renderSourcesView({
      pastedSourceImport: {
        id: 42,
        name: "Sci-Fi & Classic Favorites",
        imported: 6,
        skipped: 0,
        skipReasons: [],
      },
    });

    expect(body).toContain("border-success-500 preset-tonal-success");
    expect(body).toContain("Imported 6 books from Sci-Fi &amp; Classic Favorites.");
    expect(body).toContain("View pasted lists");
    expect(body).not.toContain("Skipped lines (");
  });

  it("renders a warning-tone banner with expandable skipped-line details and StatusRegion announcement on partial imports", () => {
    const { body } = renderSourcesView({
      pastedSourceImport: {
        id: 42,
        name: "Sci-Fi & Classic Favorites",
        imported: 6,
        skipped: 2,
        skipReasons: [
          {
            line: 1,
            text: "Summer Reading Picks",
            reason: "Unrecognized format",
          },
          {
            line: 8,
            text: "Notes to check later",
            reason: "Unrecognized format",
          },
        ],
      },
    });

    expect(body).toContain("border-warning-500 preset-tonal-warning");
    expect(body).toContain(
      "Imported 6 books from Sci-Fi &amp; Classic Favorites · 2 lines skipped.",
    );
    expect(body).toContain("View pasted lists");
    expect(body).toContain("<details");
    expect(body).toContain("Skipped lines (2)");
    expect(body).toContain("Line 1:");
    expect(body).toContain("Summer Reading Picks");
    expect(body).toContain("Line 8:");
    expect(body).toContain("Notes to check later");
    expect(body).toContain('role="status"');
  });
});

describe("SourcesView triage counts and list-panel toolbar layout", () => {
  it("includes Bookward demo books in the All status chip count on the Permanent panel", () => {
    const secondPermanent: PageSource = {
      ...sampleSource,
      id: 18,
      name: "Locus Forthcoming",
      label: "Locus Forthcoming",
      url: "https://locus.example/rss.xml",
      enabled: 0,
    };
    const { body } = renderSourcesView(null, [sampleSource, secondPermanent]);

    // 2 permanent custom sources + 1 Bookward demo books = 3
    expect(body).not.toContain("segmented-tab-count");
    expect(body).not.toContain("bg-current/15");
    expect(body).toMatch(
      /aria-label="Filter sources by status"[\s\S]*?aria-pressed="true"[\s\S]*?<span>All<\/span>\s*<span[^>]*class="[^"]*preset-tonal-primary[^"]*"[^>]*>3<\/span>/,
    );
    expect(body).toMatch(
      /aria-label="Filter sources by status"[\s\S]*?aria-pressed="false"[\s\S]*?<span>Active<\/span>\s*<span[^>]*class="[^"]*border border-surface-300-700\/60[^"]*"[^>]*>2<\/span>/,
    );
  });

  it("mounts the search and status filter toolbar inside #sources-active-panel below SegmentedTabs and omits it on Import", () => {
    const permanentRender = renderSourcesView(null, [sampleSource]);
    const tablistIdx = permanentRender.body.indexOf('aria-label="Sources sections"');
    const panelIdx = permanentRender.body.indexOf('id="sources-active-panel"');
    const searchIdx = permanentRender.body.indexOf('id="sources-search-input"');
    const chipsIdx = permanentRender.body.indexOf('aria-label="Filter sources by status"');

    expect(tablistIdx).toBeGreaterThan(-1);
    expect(panelIdx).toBeGreaterThan(tablistIdx);
    expect(searchIdx).toBeGreaterThan(panelIdx);
    expect(chipsIdx).toBeGreaterThan(panelIdx);

    const importRender = renderSourcesView(
      {
        opmlImport: {
          imported: 1,
          duplicates: 0,
          skipped: 0,
          skipReasons: [],
        },
      },
      [sampleSource],
    );
    expect(importRender.body).not.toContain('id="sources-search-input"');
    expect(importRender.body).not.toContain('aria-label="Filter sources by status"');
  });
});

describe("SourcesView Check a book history links and catalog match backfill", () => {
  it("uses filter=read and filter=rejected query params on View in History links", () => {
    const readRender = renderSourcesView({
      bookCheck: {
        candidate_id: 42,
        candidate_status: "read",
        title: "Dune",
        author: "Frank Herbert",
        description: "Set on Arrakis.",
        cover_url: "",
        genres: ["Science Fiction"],
        score: 88,
        verdict: "Strong match",
        explanation: ["Matches your taste."],
        has_reads: true,
        library_status: "read",
        library_rating: 5,
      },
    });
    expect(readRender.body).toContain('href="/?view=decisions&amp;filter=read"');
    expect(readRender.body).not.toContain("decision=read");

    const rejectedRender = renderSourcesView({
      bookCheck: {
        candidate_id: 43,
        candidate_status: "rejected",
        title: "Children of Dune",
        author: "Frank Herbert",
        description: "Third novel in the Dune series.",
        cover_url: "",
        genres: ["Science Fiction"],
        score: 41,
        verdict: "Weak match",
        explanation: ["Less aligned with recent reads."],
        has_reads: true,
        library_status: "rejected",
        library_rating: null,
      },
    });
    expect(rejectedRender.body).toContain('href="/?view=decisions&amp;filter=rejected"');
    expect(rejectedRender.body).not.toContain("decision=rejected");
  });

  it("backfills candidate_id onto matching catalog search rows so external status overrides sync", () => {
    const { body } = render(SourcesView, {
      props: {
        data: createReaderData([sampleSource]),
        sources: [sampleSource],
        profile: baseProfile,
        formState: {
          bookSearch: {
            query: "Dune Messiah",
            results: [
              {
                title: "Dune Messiah",
                author: "Frank Herbert",
                description: "Twelve years after Paul Atreides became Emperor.",
                cover_url: "",
                genres: ["Science Fiction"],
                release_date: "1969-01-01",
                date_kind: "year",
                publish_year: 1969,
                isbn13: "9780593098233",
                isbn10: "",
                provider: "openlibrary",
                provider_id: "/works/OL893416W",
                library_status: null,
                library_rating: null,
                candidate_id: null,
              },
            ],
          },
          bookCheck: {
            candidate_id: 909,
            candidate_status: "checked",
            title: "Dune Messiah",
            author: "Frank Herbert",
            description: "Twelve years after Paul Atreides became Emperor.",
            cover_url: "",
            genres: ["Science Fiction"],
            release_date: "1969-01-01",
            date_kind: "year",
            isbn13: "9780593098233",
            isbn10: "",
            score: 84,
            verdict: "Strong match",
            explanation: ["Continues the political intrigue of Dune."],
            has_reads: true,
            library_status: null,
            library_rating: null,
          },
        },
        activeView: "sources",
        defaultSourceEnabled: true,
        activeSourceCount: 1,
        sourceEnabled: (source) => source.enabled === 1,
        optimisticDefaultToggle: () => ({ commit: () => {}, rollback: () => {} }),
        optimisticSourceToggle: () => ({ commit: () => {}, rollback: () => {} }),
        setPending: () => () => {},
        withPending: () => {},
        isPending: () => false,
        announceActionError: () => {},
        onSourceEditSuccess: () => {},
        candidateStatusOverrides: { 909: "saved" },
        motionDuration: () => 0,
        motionDelay: () => 0,
      },
    });

    const savedBadges = body.match(/data-library-status="saved"/g) ?? [];
    expect(savedBadges).toHaveLength(2);
  });
});

describe("SourcesView pasted list preview keyboard accessibility", () => {
  const pastedListOne: PageSource = {
    ...sampleSource,
    id: 20,
    name: "Best of 2026",
    label: "Best of 2026",
    url: "pasted://best-2026",
    kind: "pasted",
    is_custom: false,
    lifecycle: "one_time",
    enabled: 1,
  };
  const pastedListTwo: PageSource = {
    ...sampleSource,
    id: 21,
    name: "Winter TBR",
    label: "Winter TBR",
    url: "pasted://winter-tbr",
    kind: "pasted",
    is_custom: false,
    lifecycle: "one_time",
    enabled: 1,
  };

  it("renders focusable, labelled matched and skipped lists with focus-ring in the import paste preview", () => {
    const { body } = renderSourcesView({
      pastedSourcePreview: {
        totalLines: 3,
        matched: 2,
        skipped: 1,
        items: [
          { title: "Piranesi", author: "Susanna Clarke" },
          { title: "The Left Hand of Darkness", author: "Ursula K. Le Guin" },
        ],
        skipReasons: [
          {
            line: 3,
            text: "Not a book line",
            reason: "Unrecognized format",
          },
        ],
      },
    });

    expect(body).toContain('id="paste-preview-matched-heading"');
    expect(body).toContain(
      '<ul tabindex="0" aria-labelledby="paste-preview-matched-heading" class="focus-ring mt-2 max-h-56 space-y-1 overflow-y-auto rounded-sm">',
    );
    expect(body).toContain('id="paste-preview-skipped-heading"');
    expect(body).toContain(
      '<ul tabindex="0" aria-labelledby="paste-preview-skipped-heading" class="focus-ring mt-2 max-h-48 space-y-1 overflow-y-auto rounded-sm">',
    );
  });

  it("renders focusable, source-scoped labelled matched and skipped lists with focus-ring in the inline append preview", () => {
    const { body } = renderSourcesView(
      {
        pastedSourcePreview: {
          sourceId: 21,
          totalLines: 3,
          matched: 2,
          skipped: 1,
          items: [
            { title: "Piranesi", author: "Susanna Clarke" },
            { title: "James", author: "Percival Everett" },
          ],
          skipReasons: [
            {
              line: 3,
              text: "Loose note",
              reason: "Unrecognized format",
            },
          ],
        },
      },
      [pastedListOne, pastedListTwo],
    );

    expect(body).toContain('id="append-preview-matched-heading-21"');
    expect(body).toContain(
      '<ul tabindex="0" aria-labelledby="append-preview-matched-heading-21" class="focus-ring mt-1.5 max-h-44 space-y-1 overflow-y-auto rounded-sm">',
    );
    expect(body).toContain('id="append-preview-skipped-heading-21"');
    expect(body).toContain(
      '<ul tabindex="0" aria-labelledby="append-preview-skipped-heading-21" class="focus-ring mt-1.5 max-h-36 space-y-1 overflow-y-auto rounded-sm">',
    );
    expect(body).not.toContain('id="append-preview-matched-heading-20"');
    expect(body).not.toContain('id="append-preview-skipped-heading-20"');
  });
});
