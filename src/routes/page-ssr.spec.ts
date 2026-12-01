import { describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";

const { mockPage } = vi.hoisted(() => ({
  mockPage: {
    url: new URL("http://bookward.test/?view=decisions&filter=read"),
    shallow: null as { url: URL } | null,
  },
}));

vi.mock("$app/state", () => ({
  page: mockPage,
}));

vi.mock("$app/navigation", () => ({
  invalidateAll: vi.fn(),
  pushState: vi.fn(),
}));

vi.mock("$app/forms", () => ({
  enhance: vi.fn(),
}));

import Page from "./+page.svelte";

const createPageData = () => ({
  user: {
    user_id: "user-1",
    profile_id: "profile-1",
    username: "reader",
    display_name: "Reader",
    role: "admin",
  },
  recommendation_run_id: "run-1",
  books: [],
  recommendations_has_more: false,
  recommendation_genres: [],
  decisions: [],
  decisions_has_more: false,
  decision_genres: [],
  history: [],
  readCount: 12,
  backupStatus: {
    enabled: false,
    interval_hours: 24,
    retention_count: 14,
    last_success_at: null,
    last_error: null,
    next_backup_at: null,
    backups: [],
  },
  digestReview: { requested: false, ids: [], books: [] },
  sources: [],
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
    nyt_api_key_set: false,
    librarr_url: "",
    librarr_api_key_set: false,
    librarr_media_type: "audiobook",
    source_sync_interval_hours: 24,
    digest: {
      enabled: false,
      channels: [] as Array<"discord" | "email">,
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
    associations: {
      openlibrary_enabled: false,
      openlibrary_contact: "",
      librarything_enabled: false,
      librarything_api_key_set: false,
      google_books_api_key_set: false,
    },
    llm_rerank: {
      enabled: false,
      provider: "",
      api_url: "",
      api_key_set: false,
      model: "",
    },
    api_tokens: [],
  },
});

describe("+page.svelte URL state & Read history initial render", () => {
  it("restores ?view=decisions&filter=read with a loading state instead of a false empty state", () => {
    mockPage.url = new URL("http://bookward.test/?view=decisions&filter=read");
    mockPage.shallow = null;

    const { body } = render(Page, {
      props: {
        data: createPageData() as never,
        form: null,
      },
    });

    expect(body).toContain("Your reading history.");
    expect(body).toContain("Loading your read books");
    expect(body).not.toContain("No read books yet");
  });

  it("restores ?view=saved directly into the Shortlist view", () => {
    mockPage.url = new URL("http://bookward.test/?view=saved");
    mockPage.shallow = null;

    const { body } = render(Page, {
      props: {
        data: createPageData() as never,
        form: null,
      },
    });

    expect(body).toContain("Your shortlist.");
    expect(body).toContain('aria-label="Search shortlist"');
  });

  it("renders Librarr disconnect and embedding key clear controls only when configured and restores Set up Librarr when disconnected", () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;

    const disconnectedSettings = render(Page, {
      props: {
        data: createPageData() as never,
        form: null,
      },
    }).body;
    expect(disconnectedSettings).not.toContain("Disconnect Librarr");
    expect(disconnectedSettings).not.toContain("Clear saved embedding API key");

    const configuredData = createPageData();
    configuredData.profile.librar_url = "http://librarr:5050";
    configuredData.profile.librar_connected = 1;
    configuredData.profile.librarr_url = "http://librarr:5050";
    configuredData.profile.librarr_api_key_set = true;
    configuredData.profile.embedding_api_key_set = true;

    const connectedSettings = render(Page, {
      props: {
        data: configuredData as never,
        form: null,
      },
    }).body;
    expect(connectedSettings).toContain('formaction="?/disconnectLibrar"');
    expect(connectedSettings).toContain("Disconnect Librarr");
    expect(connectedSettings).toContain("Clear saved embedding API key");

    mockPage.url = new URL("http://bookward.test/?view=saved");
    const disconnectedShortlistData = createPageData();
    disconnectedShortlistData.books = [
      {
        id: 11,
        title: "Saved Book",
        author: "Author One",
        synopsis: "Synopsis",
        cover_url: "",
        source_url: "https://example.org/saved",
        published_on: "2026-01-01",
        published_kind: "published",
        genres: ["Fiction"],
        score: 88,
        metadata_confidence: 0.9,
        reason: "Reason",
        status: "saved",
        source_name: "Feed",
        recommendation_run_id: "run-1",
      },
      {
        id: 12,
        title: "Imported Book",
        author: "Author Two",
        synopsis: "Synopsis",
        cover_url: "",
        source_url: "https://example.org/imported",
        published_on: "2026-01-01",
        published_kind: "published",
        genres: ["Fiction"],
        score: 91,
        metadata_confidence: 0.9,
        reason: "Reason",
        status: "imported",
        source_name: "Feed",
        recommendation_run_id: "run-1",
      },
    ] as never;

    const disconnectedShortlist = render(Page, {
      props: {
        data: disconnectedShortlistData as never,
        form: null,
      },
    }).body;
    expect(disconnectedShortlist).toContain("Set up Librarr");
    expect(disconnectedShortlist).not.toContain("Find in Librarr");
    expect(disconnectedShortlist).toContain("Imported Book");
  });

  it("renders OPML import, export, profile guard, and skip reasons in ?view=sources", () => {
    mockPage.url = new URL("http://bookward.test/?view=sources");
    mockPage.shallow = null;

    const { body } = render(Page, {
      props: {
        data: createPageData() as never,
        form: {
          message:
            "Added 2 permanent sources (1 duplicate, 1 skipped); background scan queued.",
          opmlImport: {
            imported: 2,
            duplicates: 1,
            skipped: 1,
            skipReasons: [
              {
                url: "http://insecure.example/feed.xml",
                reason: "Only public HTTPS feed URLs are allowed.",
              },
            ],
          },
        } as never,
      },
    });

    expect(body).toContain("OPML import &amp; export");
    expect(body).toContain('action="?/importOpml"');
    expect(body).toContain('href="/api/sources/opml"');
    expect(body).toContain('name="__profile_id" value="profile-1"');
    expect(body).toContain("2 added · 1 duplicate · 1 skipped");
    expect(body).toContain("http://insecure.example/feed.xml");
    expect(body).toContain("Only public HTTPS feed URLs are allowed.");
  });
});
