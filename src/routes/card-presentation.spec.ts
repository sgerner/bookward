import { describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";

let mockedView = "discover";
let mockedQuery = "";

vi.mock("$app/state", () => ({
  page: {
    get url() {
      return new URL(`http://bookward.test/?view=${mockedView}${mockedQuery}`);
    },
  },
}));

vi.mock("$app/navigation", () => ({
  goto: vi.fn(),
  refreshAll: vi.fn(),
}));

vi.mock("$app/forms", () => ({
  applyAction: vi.fn(),
  deserialize: vi.fn(),
  enhance: () => () => {},
}));

import Page from "./+page.svelte";

function sampleBook(overrides: Record<string, unknown> = {}) {
  return {
    id: 101,
    recommendation_run_id: "run-abc",
    title: "The Left Hand of Darkness",
    author: "Ursula K. Le Guin",
    synopsis:
      "A lone human emissary is sent to Winter, an icy world whose inhabitants have no fixed gender, where political intrigue and a perilous trek across an ice sheet reshape diplomacy and friendship forever.",
    cover_url: "",
    source_url: "https://books.example/left-hand",
    published_on: "1969-03-01",
    published_kind: "published",
    genres: ["Science fiction", "Speculative"],
    series_label: null,
    score: 81.24,
    metadata_confidence: 0.95,
    explanation: [
      'Similar to "The Dispossessed" (5★)',
      "Raised using books you shortlisted, added to Librarr, or rated highly (subject Science fiction)",
      "From Curated Sci-Fi",
      "Lowered after appearing on several recent days without a decision",
    ],
    reason: 'Similar to "The Dispossessed" (5★)',
    status: "recommended",
    ...overrides,
  };
}

function basePageData(overrides: Record<string, unknown> = {}) {
  return {
    user: { id: "u1", username: "reader", display_name: "Reader", role: "admin" },
    activeProfileId: "default",
    engineOnline: true,
    recommendation_run_id: "run-abc",
    books: [sampleBook()],
    recommendations_has_more: false,
    recommendation_genres: ["Science fiction", "Speculative"],
    decisions: [
      sampleBook({
        id: 202,
        title: "Passed Book",
        score: 74,
        status: "rejected",
      }),
      sampleBook({
        id: 203,
        title: "Deferred Book",
        score: 88.6,
        status: "maybe_later",
        defer_until: "2199-01-01",
      }),
    ],
    decisions_has_more: false,
    decisionsHasMore: false,
    decision_genres: ["Science fiction", "Speculative"],
    history: [],
    readCount: 24,
    backupStatus: {
      enabled: false,
      interval_hours: 0,
      retention_count: 0,
      last_success_at: null,
      last_error: null,
      next_backup_at: null,
      backups: [],
    },
    digestReview: {
      requested: false,
      ids: [],
      books: [],
    },
    sources: [],
    stats: {
      reads: 24,
      sources: 2,
      saved: 1,
      recommended: 1,
      embeddings: 25,
      librarrConfigured: false,
      goodreadsConfigured: false,
      goodreadsRssUrlSet: false,
      goodreadsLastSyncAt: "",
      goodreadsLastAttemptAt: "",
      goodreadsLastStatus: "",
      goodreadsLastError: "",
      nytApiKeySet: false,
    },
    profile: {
      embedding_backend: "local",
      embedding_model: "hashing-768",
      embedding_url: "",
      embedding_api_key_set: false,
      librarr_url: "",
      librarr_api_key_set: false,
      librarr_media_type: "ebook",
      source_sync_interval_hours: 24,
      api_tokens: [],
      digest: {
        enabled: false,
        channels: [],
        day: 1,
        time: "08:00",
        timezone: "UTC",
        minimum_score: 75,
        maximum_books: 5,
        only_new: true,
        app_url: "",
        discord_webhook_url_set: false,
        discord_webhook_set: false,
        email_to: "",
        email_from: "",
        smtp_host: "",
        smtp_port: 587,
        smtp_username: "",
        smtp_username_set: false,
        smtp_password_set: false,
        smtp_security: "starttls",
        last_sent_at: "",
        last_period: "",
        last_delivery: null,
        deliveries: [],
      },
    },
    ...overrides,
  };
}

describe("recommendation card presentation", () => {
  it("keeps Discover cards to a clamped synopsis, a whole-number match score and a Details button, and names each author once", () => {
    mockedView = "discover";
    const { body } = render(Page, {
      props: {
        data: basePageData({
          books: [
            sampleBook({ score: 81.24 }),
            sampleBook({
              id: 102,
              title: "The Dispossessed",
              score: 81.25,
            }),
          ],
        }) as never,
        form: null,
      },
    });

    expect(body).toContain("Match 81");
    expect(body).not.toContain("Match 81.");
    expect(body).toContain("A lone human emissary is sent to Winter");
    expect(body).toContain("line-clamp-2");
    expect(body.match(/data-card-action="details"/g)).toHaveLength(2);
    expect(body.match(/data-author-search/g)).toHaveLength(2);
    // Only the top pick explains itself on the page; other cards do so in Details.
    expect(body.match(/data-top-pick-reasons/g)).toHaveLength(1);
    expect(body.match(/Why this might be for you/g)).toHaveLength(1);
  });

  it("drops the top match label when mood search orders Discover by similarity", () => {
    mockedView = "discover";
    mockedQuery = "&search_mode=semantic&q=the";
    const { body } = render(Page, {
      props: {
        data: basePageData({
          books: [sampleBook(), sampleBook({ id: 102, title: "The Dispossessed" })],
        }) as never,
        form: null,
      },
    });
    mockedQuery = "";

    expect(body).toContain("The Dispossessed");
    expect(body).not.toContain("data-top-pick");
  });

  it("labels Passed and snoozed cards with their decision and rank", () => {
    mockedView = "decisions";
    const { body } = render(Page, {
      props: { data: basePageData() as never, form: null },
    });

    expect(body).toContain("Passed Book");
    expect(body).toContain("Match 74");
    expect(body).toContain(">Passed</span>");

    expect(body).toContain("Deferred Book");
    expect(body).toContain("Match 89");
    expect(body).toContain(">Waiting</span>");
    expect(body).not.toContain('name="run_id"');
  });

  it("renders hidden run_id inputs only on Discover cards with status=recommended and a non-empty recommendation_run_id", () => {
    mockedView = "discover";
    const discoverBody = render(Page, {
      props: {
        data: basePageData({
          books: [
            sampleBook({ id: 101, status: "recommended", recommendation_run_id: "run-discover-1" }),
            sampleBook({ id: 102, status: "recommended", recommendation_run_id: "" }),
          ],
        }) as never,
        form: null,
      },
    }).body;
    expect(discoverBody).toContain('name="run_id" value="run-discover-1"');
    expect(discoverBody).not.toContain('name="run_id" value=""');

    mockedView = "saved";
    const savedBody = render(Page, {
      props: {
        data: basePageData({
          books: [
            sampleBook({
              id: 301,
              title: "Saved Book",
              status: "saved",
              recommendation_run_id: "run-stale-should-not-render",
            }),
          ],
        }) as never,
        form: null,
      },
    }).body;
    expect(savedBody).toContain("Saved Book");
    expect(savedBody).not.toContain('name="run_id"');
  });

  it("explains Shortlist, Librarr, and Read options on non-restorable History cards", () => {
    mockedView = "decisions";
    const { body } = render(Page, {
      props: {
        data: basePageData({
          decisions: [
            sampleBook({
              id: 204,
              title: "Paused Feed Deferral",
              status: "maybe_later",
              source_enabled: false,
            }),
            sampleBook({
              id: 205,
              title: "Quarantined Rejection",
              status: "rejected",
              source_enabled: true,
              quality_status: "quarantine",
            }),
          ],
        }) as never,
        form: null,
      },
    });

    expect(body).toContain(
      "Re-enable this book’s source in Sources to return it to Discover. You can still shortlist it—and remove it later—or mark it read.",
    );
    expect(body).toContain(
      "This book has not passed Discover catalog quality checks, so it stays off Discover. You can still shortlist it—and remove it later—or mark it read.",
    );
  });

  it("suppresses the Upcoming badge on decision archive cards for reissued classics with verified first_publication_year", () => {
    mockedView = "decisions";
    const futureDate = `${new Date().getFullYear() + 1}-03-15`;
    const { body } = render(Page, {
      props: {
        data: basePageData({
          decisions: [
            sampleBook({
              id: 401,
              title: "The Hobbit",
              author: "J.R.R. Tolkien",
              status: "maybe_later",
              published_on: futureDate,
              published_kind: "day",
              first_publication_year: 1937,
            }),
            sampleBook({
              id: 402,
              title: "Forthcoming Novel",
              author: "New Author",
              status: "rejected",
              published_on: futureDate,
              published_kind: "day",
              first_publication_year: null,
            }),
          ],
        }) as never,
        form: null,
      },
    });

    expect(body).toContain("The Hobbit");
    expect(body).toContain("Forthcoming Novel");
    const upcomingBadges = body.match(/data-upcoming-badge/g) ?? [];
    expect(upcomingBadges).toHaveLength(1);
    const hobbitIndex = body.indexOf("The Hobbit");
    const forthcomingIndex = body.indexOf("Forthcoming Novel");
    const badgeIndex = body.indexOf("data-upcoming-badge");
    expect(hobbitIndex).toBeGreaterThan(-1);
    expect(forthcomingIndex).toBeGreaterThan(hobbitIndex);
    expect(badgeIndex).toBeGreaterThan(forthcomingIndex);
  });
});
