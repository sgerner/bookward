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

  it("renders hydrated 24-item maybe_later and rejected slices on first SSR paint with status-scoped genres", () => {
    const makeBook = (
      id: number,
      status: "maybe_later" | "rejected",
      title: string,
      genre: string,
    ) => ({
      id,
      recommendation_run_id: "",
      title,
      author: "Archive Author",
      cover_url: "",
      source_url: "",
      source_id: 1,
      source_name: "Archive Source",
      source_enabled: true,
      quality_status: "accepted",
      published_on: "2026-10-01",
      published_kind: "day",
      genres: [genre],
      score: 88,
      metadata_confidence: 0.9,
      synopsis: "Summary",
      explanation: ["Strong match"],
      reason: "Strong match",
      status,
    });

    mockPage.url = new URL("http://bookward.test/?view=decisions&filter=maybe_later");
    mockPage.shallow = null;

    const deferredData = {
      ...createPageData(),
      // Combined 24-item overview only has Passed books, while Deferred slice has 24 Deferred books.
      decisions: Array.from({ length: 24 }, (_, idx) =>
        makeBook(idx + 1, "rejected", `Overview Passed ${idx + 1}`, "Noir"),
      ),
      decisions_has_more: true,
      decision_genres: ["Noir", "Solarpunk"],
      decision_genres_by_status: {
        all: ["Noir", "Solarpunk"],
        maybe_later: ["Solarpunk"],
        rejected: ["Noir"],
      },
      decision_slice: {
        status: "maybe_later" as const,
        items: Array.from({ length: 24 }, (_, idx) =>
          makeBook(200 + idx, "maybe_later", `Hydrated Deferred ${idx + 1}`, "Solarpunk"),
        ),
        has_more: true,
      },
    };

    const { body: deferredBody } = render(Page, {
      props: {
        data: deferredData as never,
        form: null,
      },
    });

    expect(deferredBody).toContain("Past decisions.");
    expect(deferredBody).toContain("Hydrated Deferred 1");
    expect(deferredBody).toContain("Hydrated Deferred 24");
    expect(deferredBody).toContain("Load more decisions");
    expect(deferredBody).not.toContain("No deferred books");
    expect(deferredBody).not.toContain("Overview Passed 1");
    expect(deferredBody).toContain('<option value="Solarpunk"');
    expect(deferredBody).not.toContain('<option value="Noir"');

    mockPage.url = new URL("http://bookward.test/?view=decisions&filter=rejected");
    const passedData = {
      ...deferredData,
      decision_slice: {
        status: "rejected" as const,
        items: Array.from({ length: 24 }, (_, idx) =>
          makeBook(300 + idx, "rejected", `Hydrated Passed ${idx + 1}`, "Noir"),
        ),
        has_more: false,
      },
    };

    const { body: passedBody } = render(Page, {
      props: {
        data: passedData as never,
        form: null,
      },
    });

    expect(passedBody).toContain("Hydrated Passed 1");
    expect(passedBody).toContain("Hydrated Passed 24");
    expect(passedBody).not.toContain("No passed books");
    expect(passedBody).toContain('<option value="Noir"');
    expect(passedBody).not.toContain('<option value="Solarpunk"');
  });

  it("renders a loading state instead of a false empty state when SSR lacks a hydrated status slice", () => {
    mockPage.url = new URL("http://bookward.test/?view=decisions&filter=maybe_later");
    mockPage.shallow = null;

    const { body } = render(Page, {
      props: {
        data: createPageData() as never,
        form: null,
      },
    });

    expect(body).toContain("Loading past decisions");
    expect(body).not.toContain("No deferred books");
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
