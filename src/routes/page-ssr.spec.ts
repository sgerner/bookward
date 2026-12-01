import { describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";

const { mockPage } = vi.hoisted(() => ({
  mockPage: {
    url: new URL("http://bookward.test/?view=decisions&filter=read"),
    shallow: null as { url: URL } | null,
    status: 200,
    error: null as { message?: string } | null,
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
import ErrorPage from "./+error.svelte";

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
    unreadable_secrets: [] as string[],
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

  it("renders contextual recovery notices in Settings cards when unreadable_secrets is populated without leaking secrets", () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;
    const data = createPageData();
    data.profile.unreadable_secrets = [
      "goodreads_rss_url",
      "librarr_api_key",
      "embedding_api_key",
      "association_google_books_api_key",
      "llm_rerank_api_key",
      "digest_discord_webhook_url",
      "digest_smtp_password",
      "nyt_api_key",
      "association_librarything_api_key",
    ];

    const { body } = render(Page, {
      props: {
        data: data as never,
        form: null,
      },
    });

    expect(body).toContain(
      "Saved Goodreads RSS feed link could not be decrypted with the active key.",
    );
    expect(body).toContain(
      "Saved Librarr API key could not be decrypted with the active key.",
    );
    expect(body).toContain(
      "Saved embedding API key could not be decrypted with the active key.",
    );
    expect(body).toContain(
      "Saved Google Books API key could not be decrypted with the active key.",
    );
    expect(body).toContain(
      "Saved LLM reranker API key could not be decrypted with the active key.",
    );
    expect(body).toContain(
      "Saved Discord webhook and SMTP credentials could not be decrypted with the active key.",
    );
    expect(body).toContain(
      "Saved NYT Books API key could not be decrypted with the active key.",
    );
    expect(body).toContain(
      "Saved LibraryThing API key could not be decrypted with the active key.",
    );
    expect(body).not.toContain("fernet:");
    expect(body).not.toContain(".secret.key");
  });

  it("preserves upstream HTTP 500 messages and shows Open Settings link on +error.svelte", () => {
    mockPage.status = 500;
    mockPage.error = {
      message: "Stored integration secret could not be decrypted with the active key.",
    };

    const { body } = render(ErrorPage);
    expect(body).toContain("Something went wrong");
    expect(body).toContain(
      "Stored integration secret could not be decrypted with the active key.",
    );
    expect(body).toContain('href="/?view=settings"');
    expect(body).toContain("Open Settings");

    mockPage.status = 200;
    mockPage.error = null;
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
