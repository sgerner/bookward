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

  it("renders Settings backup origin badges, manifest item counts, human timestamps, registry-scope note, and preserves all 10 Settings cards in order", () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;

    const data = createPageData();
    data.backupStatus = {
      enabled: true,
      interval_hours: 24,
      retention_count: 7,
      last_success_at: "2026-11-28T15:45:00+00:00",
      last_error: null,
      next_backup_at: "2026-11-29T15:45:00+00:00",
      backups: [
        {
          id: "bookward-20261128T160000Z-aaaa1111",
          created_at: "2026-11-28T16:00:00+00:00",
          size_bytes: 524288,
          trigger: "safety",
          reads_count: 14,
          shortlist_count: 5,
          sources_count: 3,
        },
        {
          id: "bookward-20261128T154500Z-bbbb2222",
          created_at: "2026-11-28T15:45:00+00:00",
          size_bytes: 512000,
          trigger: "manual",
          reads_count: 12,
          shortlist_count: 4,
          sources_count: 1,
        },
        {
          id: "bookward-20261127T154500Z-cccc3333",
          created_at: "2026-11-27T15:45:00+00:00",
          size_bytes: 491520,
          trigger: "scheduled",
          reads_count: 1,
          shortlist_count: 0,
          sources_count: 2,
        },
        {
          id: "bookward-20251201T000000Z-dddd4444",
          created_at: "2025-12-01T00:00:00+00:00",
          size_bytes: 409600,
          trigger: "unknown",
          reads_count: null,
          shortlist_count: null,
          sources_count: null,
        },
      ],
    } as never;

    const { body } = render(Page, {
      props: {
        data: data as never,
        form: null,
      },
    });

    expect(body).toContain("Nov 28, 2026, 3:45 PM UTC");
    expect(body).toContain("Nov 28, 2026, 4:00 PM UTC");
    expect(body).toContain("Pre-restore safety");
    expect(body).toContain("Manual");
    expect(body).toContain("Scheduled");
    expect(body).toContain("Saved snapshot");
    expect(body).toContain("14 reads · 5 shortlisted · 3 sources");
    expect(body).toContain("12 reads · 4 shortlisted · 1 source");
    expect(body).toContain("1 read · 0 shortlisted · 2 sources");
    expect(body).toContain("central account registry");
    expect(body).toContain("bkw_");

    const expectedHeadings = [
      "Backup &amp; recovery",
      "Goodreads RSS",
      "CSV library export",
      "Librarr",
      "Embedding provider",
      "Google Books API",
      "Catalog audit",
      "LLM reranker",
      "API access",
      "Weekly digest",
    ];
    let previousIndex = -1;
    for (const heading of expectedHeadings) {
      const idx = body.indexOf(heading);
      expect(idx).toBeGreaterThan(previousIndex);
      previousIndex = idx;
    }
  });

  it("resets readingHistory, readingHistoryState, score state, and paged lists after a restore-backup action", async () => {
    const { readFileSync } = await import("node:fs");
    const { resolve } = await import("node:path");
    const source = readFileSync(resolve(process.cwd(), "src/routes/+page.svelte"), "utf8");

    expect(source).toContain('use:enhance={setPending("restore-backup")}');
    expect(source).toMatch(
      /if\s*\(\s*actionKey\s*===\s*"sync"\s*\|\|\s*actionKey\s*===\s*"restore-backup"\s*\)\s*\{\s*resetClientPagination\(\);/s,
    );
    expect(source).toMatch(
      /actionKey\s*===\s*"restore-backup"\s*\)\s*\{\s*resetReadingHistory\(\);/s,
    );
    expect(source).toMatch(
      /function resetReadingHistory\(\)\s*\{[\s\S]*?readingHistoryScoreController\.reset\(\);[\s\S]*?readingHistory\s*=\s*\[\];[\s\S]*?readingHistoryState\s*=\s*"idle";/,
    );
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
