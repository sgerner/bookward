import { beforeAll, describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";
import { shouldResetReadingHistoryAfterAction } from "../lib/page-state";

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
  goto: vi.fn(),
  refreshAll: vi.fn(),
}));

vi.mock("$app/forms", () => ({
  enhance: vi.fn(),
}));

import Page from "./+page.svelte";
import { load } from "./+page.js";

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
    recovery_hold: false,
    recovery_hold_at: null,
    last_success_at: null,
    last_error: null,
    next_backup_at: null,
    backups: [],
  },
  digestReview: {
    requested: false,
    ids: [] as number[],
    books: [] as Array<Record<string, unknown>>,
  },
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
    unreadable_secrets: [] as string[],
  },
});

describe("+page.svelte URL state & Read history initial render", () => {
  // This file runs first, so it pays for loading Chrome from a cold disk on a fresh CI
  // runner. Do that here so the cost does not count against the first browser test.
  beforeAll(async () => {
    const session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.close();
  }, 90_000);

  it("shows pairwise restrictions and visible incompatibility only when deployed", async () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;
    const raw = createPageData();
    const renderSettings = async (settings: Record<string, unknown>) => {
      const data = await load({
        url: mockPage.url,
        data: { ...raw, profile: { ...raw.profile, llm_rerank: { ...raw.profile.llm_rerank, ...settings } } } as never,
      } as never);
      return render(Page, { props: { data: data as never, form: null } }).body;
    };
    const standard = await renderSettings({ pairwise_enabled: false });
    expect(standard).toContain("connect a cloud provider");
    expect(standard).not.toContain("Pairwise reranking makes short comparisons");
    const incompatible = await renderSettings({ pairwise_enabled: true, mode: "cloud" });
    expect(incompatible).toContain("Pairwise reranking makes short comparisons");
    expect(incompatible).toContain("These settings are incompatible with pairwise reranking");
    expect(incompatible).toContain("Choose Ollama mode");
    expect(incompatible).not.toContain("connect a cloud provider");
    const local = await renderSettings({ pairwise_enabled: true, mode: "ollama", model: "qwen:7b", api_url: "http://ollama:11434" });
    expect(local).toContain("local endpoint allowed by the server");
    expect(local).not.toContain("These settings are incompatible");
  });

  it("renders a status-filtered Past decisions SSR slice before client pagination starts", async () => {
    mockPage.url = new URL("http://bookward.test/?view=decisions&filter=waiting");
    mockPage.shallow = null;
    const data = await load({
      url: mockPage.url,
      data: {
        ...createPageData(),
        decisions: [],
        decisions_has_more: false,
        decision_slice: {
          status: "waiting",
          items: [
            {
              id: 9401,
              recommendation_run_id: "",
              title: "SSR Deferred Book",
              author: "Reader",
              cover_url: "",
              source_url: "https://example.com/ssr-deferred",
              source_id: null,
              source_name: "Curated",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "2024-03-01",
              published_kind: "publication",
              genres: ["Fantasy"],
              series_label: null,
              score: 40,
              metadata_confidence: 0.9,
              synopsis: "",
              explanation: [],
              reason: "Deferred by the reader",
              status: "maybe_later",
              defer_until: "2199-01-01",
            },
          ],
          has_more: true,
        },
      } as never,
    } as never);

    const { body } = render(Page, {
      props: {
        data: data as never,
        form: null,
      },
    });

    expect(body).toContain("SSR Deferred Book");
    expect(body).toContain("Load more decisions");
    expect(body).not.toContain("No books are waiting");
    expect(body).not.toContain("Loading past decisions");
  });

  it("restores ?view=decisions&filter=read with a loading state instead of a false empty state", async () => {
    mockPage.url = new URL("http://bookward.test/?view=decisions&filter=read");
    mockPage.shallow = null;
    const data = await load({
      url: mockPage.url,
      data: createPageData() as never,
    } as never);

    const { body } = render(Page, {
      props: {
        data: data as never,
        form: null,
      },
    });

    expect(body).toContain("Your reading history.");
    expect(body).toContain("Loading your read books");
    expect(body).not.toContain("No read books yet");
  });

  it("restores ?view=saved directly into the Shortlist view", async () => {
    mockPage.url = new URL("http://bookward.test/?view=saved");
    mockPage.shallow = null;
    const data = await load({
      url: mockPage.url,
      data: createPageData() as never,
    } as never);

    const { body } = render(Page, {
      props: {
        data: data as never,
        form: null,
      },
    });

    expect(body).toContain("Your shortlist.");
    expect(body).toContain('aria-label="Search shortlist"');
  });

  it("distinguishes persisted recovery hold banner copy from unreadable hold status in Settings", async () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;

    const persistedRaw = createPageData();
    Object.assign(persistedRaw.backupStatus, {
      enabled: true,
      recovery_hold: true,
      recovery_hold_at: "2026-11-21T20:00:00+00:00",
      backups: [
        {
          id: "bookward-20261120T190000Z-aaaa1111",
          created_at: "2026-11-20T19:00:00+00:00",
          size_bytes: 65536,
        },
      ],
    });
    const persistedData = await load({
      url: mockPage.url,
      data: persistedRaw as never,
    } as never);
    const persistedRender = render(Page, {
      props: {
        data: persistedData as never,
        form: null,
      },
    });
    expect(persistedRender.body).toContain("Recovery hold · backups paused");
    expect(persistedRender.body).toContain(
      "Recovery hold active — scheduled backups are paused",
    );
    expect(persistedRender.body).toContain(
      "python -m afterword_engine.auth_admin release-hold profile-1 --confirm",
    );
    expect(persistedRender.body).toContain(
      "Snapshot this current database while keeping the recovery hold active",
    );
    expect(persistedRender.body).toContain('name="confirmRecoveryHold"');
    expect(persistedRender.body).not.toContain("?/dismissRecoveryHold");

    const readerHoldRaw = createPageData();
    Object.assign(readerHoldRaw, {
      user: {
        id: "reader-2",
        profile_id: "7f4c91e2b0484d1aa3c95f8102e4b7d1",
        username: "maya",
        display_name: "Maya Lin",
        role: "user",
        must_change_password: false,
      },
    });
    Object.assign(readerHoldRaw.backupStatus, {
      enabled: true,
      recovery_hold: true,
      recovery_hold_at: "2026-11-21T20:00:00+00:00",
      backups: [
        {
          id: "bookward-20261120T190000Z-aaaa1111",
          created_at: "2026-11-20T19:00:00+00:00",
          size_bytes: 65536,
        },
      ],
    });
    const readerHoldData = await load({
      url: mockPage.url,
      data: readerHoldRaw as never,
    } as never);
    const readerHoldRender = render(Page, {
      props: {
        data: readerHoldData as never,
        form: null,
      },
    });
    expect(readerHoldRender.body).toContain(
      "python -m afterword_engine.auth_admin release-hold 7f4c91e2b0484d1aa3c95f8102e4b7d1 --confirm",
    );

    const legacyFallbackRaw = createPageData();
    Object.assign(legacyFallbackRaw.user, { profile_id: "" });
    Object.assign(legacyFallbackRaw.backupStatus, {
      enabled: true,
      recovery_hold: true,
      recovery_hold_at: "2026-11-21T20:00:00+00:00",
    });
    const legacyFallbackData = await load({
      url: mockPage.url,
      data: legacyFallbackRaw as never,
    } as never);
    const legacyFallbackRender = render(Page, {
      props: {
        data: legacyFallbackData as never,
        form: null,
      },
    });
    expect(legacyFallbackRender.body).toContain(
      "python -m afterword_engine.auth_admin release-hold legacy --confirm",
    );

    const unreadableRaw = createPageData();
    Object.assign(unreadableRaw.backupStatus, {
      enabled: true,
      recovery_hold: true,
      recovery_hold_at: null,
      last_error: "Backup status is temporarily unavailable.",
      backups: [
        {
          id: "bookward-20261120T190000Z-aaaa1111",
          created_at: "2026-11-20T19:00:00+00:00",
          size_bytes: 65536,
        },
      ],
    });
    const unreadableData = await load({
      url: mockPage.url,
      data: unreadableRaw as never,
    } as never);
    const unreadableRender = render(Page, {
      props: {
        data: unreadableData as never,
        form: null,
      },
    });
    expect(unreadableRender.body).toContain("Recovery hold · backups paused");
    expect(unreadableRender.body).toContain(
      "Scheduled backups paused — recovery hold status could not be read",
    );
    expect(unreadableRender.body).toContain(
      "Bookward could not read recovery-hold status from the current profile database",
    );
    expect(unreadableRender.body).not.toContain(
      "Recovery hold active — recovery hold status",
    );
    expect(unreadableRender.body).not.toContain(
      "Recovery hold active — scheduled backups are paused",
    );
    expect(unreadableRender.body).toContain('name="confirmRecoveryHold"');
    expect(unreadableRender.body).not.toContain("?/dismissRecoveryHold");
  });

  it("stacks backup directory read error under recovery hold without misleading zero-snapshot copy in Settings", async () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;

    const directoryErrorMessage =
      "Could not read the private Bookward backup directory. Check container read and execute permissions on the mounted backup path.";
    const unreadableDirRaw = createPageData();
    Object.assign(unreadableDirRaw.backupStatus, {
      enabled: true,
      recovery_hold: true,
      recovery_hold_at: "2026-11-21T20:00:00+00:00",
      last_success_at: null,
      last_error: directoryErrorMessage,
      backups: [],
    });
    const unreadableDirData = await load({
      url: mockPage.url,
      data: unreadableDirRaw as never,
    } as never);
    const unreadableDirRender = render(Page, {
      props: {
        data: unreadableDirData as never,
        form: null,
      },
    });
    expect(unreadableDirRender.body).toContain("Recovery hold · backups paused");
    expect(unreadableDirRender.body).toContain(
      "Recovery hold active — scheduled backups are paused",
    );
    expect(unreadableDirRender.body).toContain(
      "Automatic snapshots and retention pruning remain paused while recovery snapshots on disk cannot be listed.",
    );
    expect(unreadableDirRender.body).toContain(
      "afterword_engine.auth_admin release-hold",
    );
    expect(unreadableDirRender.body).toContain(directoryErrorMessage);
    expect(unreadableDirRender.body).toContain(
      "Snapshots cannot be listed until backup directory access recovers.",
    );
    expect(unreadableDirRender.body).toContain(
      "Recovery snapshots are unavailable because the backup directory could not be read.",
    );
    expect(unreadableDirRender.body).not.toContain("0 recovery snapshots");
    expect(unreadableDirRender.body).not.toContain(
      "Create a backup before using restore.",
    );
    expect(unreadableDirRender.body).not.toContain(
      "No backup files are available yet.",
    );
    expect(unreadableDirRender.body).not.toContain("?/dismissRecoveryHold");

    const emptyHoldRaw = createPageData();
    Object.assign(emptyHoldRaw.backupStatus, {
      enabled: true,
      recovery_hold: true,
      recovery_hold_at: "2026-11-21T20:00:00+00:00",
      last_error: null,
      backups: [],
    });
    const emptyHoldData = await load({
      url: mockPage.url,
      data: emptyHoldRaw as never,
    } as never);
    const emptyHoldRender = render(Page, {
      props: {
        data: emptyHoldData as never,
        form: null,
      },
    });
    expect(emptyHoldRender.body).not.toContain("0 recovery snapshots");
    expect(emptyHoldRender.body).not.toContain(
      "Create a backup before using restore.",
    );
    expect(emptyHoldRender.body).toContain(
      "No readable recovery snapshots were found in the backup directory.",
    );
  });

  it("renders Weekly digest preview action, off-schedule channel controls, and per-channel delivery statuses", async () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;

    const rawData = createPageData();
    rawData.profile.digest = {
      ...rawData.profile.digest,
      channels: ["discord"],
      discord_webhook_set: true,
      email_to: "reader@example.com",
      email_from: "bookward@example.com",
      smtp_host: "smtp.example.com",
      last_period: "2026-W47",
      last_delivery: {
        id: "deliv-email-1",
        period_key: "2026-W47",
        channel: "email",
        status: "failed",
        error: "SMTP timeout",
        updated_at: "2026-11-28 09:00:00",
      },
      channel_deliveries: {
        discord: {
          id: "deliv-discord-1",
          period_key: "2026-W47",
          channel: "discord",
          status: "sent",
          error: null,
          updated_at: "2026-11-28 08:59:00",
        },
        email: {
          id: "deliv-email-1",
          period_key: "2026-W47",
          channel: "email",
          status: "failed",
          error: "SMTP timeout",
          updated_at: "2026-11-28 09:00:00",
        },
      },
    } as never;

    const data = await load({
      url: mockPage.url,
      data: rawData as never,
    } as never);

    const { body } = render(Page, {
      props: {
        data: data as never,
        form: null,
      },
    });

    expect(body).toContain("Preview matching books");
    expect(body).toContain("SMTP saved · off schedule");
    expect(body).toContain("Edit SMTP settings");
    expect(body).toContain("Send discord test");
    expect(body).toContain("Send email test");
    expect(body).toContain("Discord weekly delivery");
    expect(body).toContain("Email weekly delivery");
    expect(body).toContain("(2026-W47)");
    expect(body).toContain("<strong>sent</strong>");
    expect(body).toContain("<strong>failed</strong>");
    expect(body).toContain("SMTP timeout");
    expect(body).toContain('value="deliv-email-1"');
    expect(body).toContain('aria-label="Retry email delivery"');
  });

  it("renders Settings backup origin badges, manifest item counts, human timestamps, registry-scope note, and preserves all 10 Settings cards in order", async () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;

    const rawData = createPageData();
    rawData.backupStatus = {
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

    const data = await load({
      url: mockPage.url,
      data: rawData as never,
    } as never);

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
    expect(body).toContain("Dec 1, 2025, 12:00 AM UTC · Saved snapshot · 400 KB");
    expect(body).not.toContain("null read");
    expect(body).not.toContain("undefined");
    expect(body).toContain("central account registry");
    expect(body).toContain("bkw_");
    expect(body).toContain('href="/api/v1/docs"');
    expect(body).toContain("Interactive API docs");
    expect(body).toContain('href="/api/v1/openapi.json"');
    expect(body).toContain("OpenAPI schema");

    const expectedHeadings = [
      "Backup &amp; recovery",
      "Goodreads RSS",
      "Import a CSV file",
      "Librarr",
      "How Bookward matches books",
      "Google Books API",
      "Catalog audit",
      "LLM reranker",
      "API access",
      "Weekly digest",
    ];
    const panel = body.slice(body.indexOf('id="settings-active-panel"'));
    let previousIndex = -1;
    for (const heading of expectedHeadings) {
      const idx = panel.indexOf(heading);
      expect(idx).toBeGreaterThan(previousIndex);
      previousIndex = idx;
    }
    expect(panel).toContain(".json");
    expect(panel).toContain("application/json");
  });

  it("renders Libby preview summary with active loan and hold counts in SettingsView", async () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;
    const rawData = createPageData();
    const data = await load({
      url: mockPage.url,
      data: rawData as never,
    } as never);
    const { body } = render(Page, {
      props: {
        data: data as never,
        form: {
          csvPreview: {
            source: "libby_timeline",
            provider: "Libby",
            totalRows: 5,
            readyToImport: 1,
            shelves: { "to-read": 1, "currently-reading": 1, "did-not-finish": 0 },
            shelfItems: 2,
            activeLoans: 1,
            activeHolds: 1,
            duplicatesMerged: 2,
            skipped: 1,
            invalidRatings: 0,
            importableInvalidRatings: 0,
            uniqueTags: 0,
            taggedBooks: 0,
            items: [
              {
                title: "The Left Hand of Darkness",
                author: "Ursula K. Le Guin",
                rating: null,
                readAt: "2026-01-28",
              },
            ],
            skipReasons: [
              {
                rowNumber: 5,
                title: "Sampled Book",
                reason: "Unsupported activity type: Sampled",
              },
            ],
            invalidRatingRows: [],
            duplicateRows: [],
          },
        },
      } as never,
    });
    expect(body).toContain(
      "Detected format: Libby · 1 book ready · 2 shelf items · 1 active loan · 1 active hold · 2 duplicates merged · 1 skipped",
    );
    expect(body).toContain("Unsupported activity type: Sampled");
  });

  it("renders inline CSV column mapper and conflict-mode radio group in SettingsView", async () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;
    const rawData = createPageData();
    const data = await load({
      url: mockPage.url,
      data: rawData as never,
    } as never);
    const { body } = render(Page, {
      props: {
        data: data as never,
        form: {
          csvPreview: {
            source: "custom_csv",
            provider: "Custom CSV",
            needsColumnMapping: false,
            detectedHeaders: ["Book Name", "Creator", "My Score", "Shelves", "Internal Code"],
            sampleColumns: [
              {
                header: "Book Name",
                samples: ["The Left Hand of Darkness", "Piranesi"],
                suggestedField: "title",
              },
              {
                header: "Creator",
                samples: ["Ursula K. Le Guin", "Susanna Clarke"],
                suggestedField: "author",
              },
              {
                header: "My Score",
                samples: ["5", "4.5"],
                suggestedField: "rating",
              },
              {
                header: "Shelves",
                samples: ["sci-fi", "favorites"],
                suggestedField: "tags",
              },
              {
                header: "Internal Code",
                samples: ["LIB-0041", "LIB-0092"],
                suggestedField: "",
              },
            ],
            appliedColumnMap: {
              "Book Name": "title",
              Creator: "author",
              "My Score": "rating",
              Shelves: "tags",
            },
            totalRows: 42,
            readyToImport: 42,
            matchedExisting: 18,
            matchedById: 18,
            newBooks: 24,
            shelves: { "to-read": 0, "currently-reading": 0, "did-not-finish": 0 },
            shelfItems: 0,
            duplicatesMerged: 0,
            skipped: 0,
            invalidRatings: 0,
            importableInvalidRatings: 0,
            uniqueTags: 2,
            taggedBooks: 2,
            items: [
              {
                title: "The Left Hand of Darkness",
                author: "Ursula K. Le Guin",
                rating: 5,
                readAt: "2025-01-15",
                tags: ["sci-fi", "favorites"],
              },
            ],
            skipReasons: [],
            invalidRatingRows: [],
            duplicateRows: [],
          },
        },
      } as never,
    });
    expect(body).toContain("42 books ready to import (18 matched by Bookward ID, 24 new)");
    expect(body).toContain('data-testid="csv-column-mapper"');
    expect(body).toContain("5 columns detected");
    expect(body).toContain("Book Name");
    expect(body).toContain("The Left Hand of Darkness, Piranesi");
    expect(body).toContain('aria-label="Bookward field for Book Name"');
    expect(body).toContain('name="column_map"');
    expect(body).toContain('data-testid="csv-conflict-mode-fieldset"');
    expect(body).toContain("18 existing books matched — choose how to handle updates");
    expect(body).toContain("Merge (default) — keep existing tags and fill blanks");
    expect(body).toContain("Fill missing fields only — never overwrite saved details");
    expect(body).toContain("Use CSV values — replace titles, ratings, and tags from this file");
  });

  it("styles healthy Libby Timeline previews and imports as success and updates the sync button label", async () => {
    const returnedReason =
      "Returned loan: Libby doesn't record whether it was finished";
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;
    const rawData = createPageData();
    const data = await load({
      url: mockPage.url,
      data: rawData as never,
    } as never);

    // 1. Active-loan + active-hold preview with returned-loan skip
    const activePreview = render(Page, {
      props: {
        data: data as never,
        form: {
          csvPreview: {
            source: "libby_timeline",
            provider: "Libby",
            totalRows: 3,
            readyToImport: 0,
            shelves: { "to-read": 1, "currently-reading": 1, "did-not-finish": 0 },
            shelfItems: 2,
            activeLoans: 1,
            activeHolds: 1,
            duplicatesMerged: 0,
            skipped: 1,
            invalidRatings: 0,
            importableInvalidRatings: 0,
            uniqueTags: 0,
            taggedBooks: 0,
            items: [],
            skipReasons: [
              {
                rowNumber: 3,
                title: "Piranesi",
                reason: returnedReason,
              },
            ],
            invalidRatingRows: [],
            duplicateRows: [],
          },
        },
      } as never,
    });
    const activePreviewPanel = activePreview.body.slice(
      activePreview.body.indexOf("data-csv-preview-panel"),
      activePreview.body.indexOf("Preview import"),
    );
    expect(activePreview.body).toContain(
      "Detected format: Libby · 2 shelf items · 1 active loan · 1 active hold · 1 skipped",
    );
    expect(activePreview.body).not.toContain("0 books ready");
    expect(activePreviewPanel).toContain("border-success-500 preset-tonal-success");
    expect(activePreviewPanel).not.toContain("border-warning-500 preset-tonal-warning");
    expect(activePreview.body).toContain("Sync 1 Libby loan and 1 hold");
    expect(activePreview.body).toContain(returnedReason);

    // 2. Return-only preview (only returned-loan skips)
    const returnOnlyPreview = render(Page, {
      props: {
        data: data as never,
        form: {
          csvPreview: {
            source: "libby_timeline",
            provider: "Libby",
            totalRows: 2,
            readyToImport: 0,
            shelves: { "to-read": 0, "currently-reading": 0, "did-not-finish": 0 },
            shelfItems: 0,
            duplicatesMerged: 0,
            skipped: 2,
            invalidRatings: 0,
            importableInvalidRatings: 0,
            uniqueTags: 0,
            taggedBooks: 0,
            items: [],
            skipReasons: [
              { rowNumber: 1, title: "Piranesi", reason: returnedReason },
              { rowNumber: 2, title: "The Dispossessed", reason: returnedReason },
            ],
            invalidRatingRows: [],
            duplicateRows: [],
          },
        },
      } as never,
    });
    const returnOnlyPreviewPanel = returnOnlyPreview.body.slice(
      returnOnlyPreview.body.indexOf("data-csv-preview-panel"),
      returnOnlyPreview.body.indexOf("Preview import"),
    );
    expect(returnOnlyPreview.body).toContain("Detected format: Libby · 2 skipped");
    expect(returnOnlyPreview.body).not.toContain("0 books ready");
    expect(returnOnlyPreviewPanel).toContain("border-success-500 preset-tonal-success");
    expect(returnOnlyPreviewPanel).not.toContain("border-warning-500 preset-tonal-warning");
    expect(returnOnlyPreview.body).toContain("Sync Libby timeline");
    expect(returnOnlyPreview.body).toContain("Skipped &amp; invalid rows (2)");

    // 3. Return-only post-import summary
    const returnOnlyImport = render(Page, {
      props: {
        data: data as never,
        form: {
          csvImport: {
            imported: 0,
            source: "libby_timeline",
            provider: "Libby",
            totalRows: 1,
            shelves: { "to-read": 0, "currently-reading": 0, "did-not-finish": 0 },
            shelfItems: 0,
            duplicatesMerged: 0,
            skipped: 1,
            invalidRatings: 0,
            uniqueTags: 0,
            taggedBooks: 0,
            skipReasons: [
              { rowNumber: 1, title: "Piranesi", reason: returnedReason },
            ],
            invalidRatingRows: [],
            duplicateRows: [],
          },
        },
      } as never,
    });
    const returnOnlyImportPanel = returnOnlyImport.body.slice(
      returnOnlyImport.body.indexOf("data-csv-import-summary"),
      returnOnlyImport.body.indexOf("Preview import"),
    );
    expect(returnOnlyImport.body).toContain("Synced Libby timeline · 1 skipped");
    expect(returnOnlyImport.body).not.toContain("Imported 0 books from Libby");
    expect(returnOnlyImportPanel).toContain("border-success-500 preset-tonal-success");
    expect(returnOnlyImportPanel).not.toContain("border-warning-500 preset-tonal-warning");
    expect(returnOnlyImportPanel).toContain("Skipped &amp; invalid rows (1)");
    expect(returnOnlyImportPanel).toContain(returnedReason);
  });

  it("keeps warning styling for Libby Timeline exports with unsupported activities or zero processed rows", async () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;
    const rawData = createPageData();
    const data = await load({
      url: mockPage.url,
      data: rawData as never,
    } as never);

    const unsupportedImport = render(Page, {
      props: {
        data: data as never,
        form: {
          csvImport: {
            imported: 0,
            source: "libby_timeline",
            provider: "Libby",
            totalRows: 2,
            shelves: { "to-read": 0, "currently-reading": 1, "did-not-finish": 0 },
            shelfItems: 1,
            activeLoans: 1,
            duplicatesMerged: 0,
            skipped: 1,
            invalidRatings: 0,
            uniqueTags: 0,
            taggedBooks: 0,
            skipReasons: [
              {
                rowNumber: 2,
                title: "Sampled Book",
                reason: "Unsupported activity type: Sampled",
              },
            ],
            invalidRatingRows: [],
            duplicateRows: [],
          },
        },
      } as never,
    });
    const unsupportedPanel = unsupportedImport.body.slice(
      unsupportedImport.body.indexOf("data-csv-import-summary"),
      unsupportedImport.body.indexOf("Preview import"),
    );
    expect(unsupportedPanel).toContain("border-warning-500 preset-tonal-warning");
    expect(unsupportedPanel).not.toContain("border-success-500 preset-tonal-success");
    expect(unsupportedPanel).toContain(
      "Synced Libby timeline · 1 shelf item · 1 active loan · 1 skipped",
    );
    expect(unsupportedPanel).toContain("Unsupported activity type: Sampled");

    const emptyImport = render(Page, {
      props: {
        data: data as never,
        form: {
          csvImport: {
            imported: 0,
            source: "libby_timeline",
            provider: "Libby",
            totalRows: 0,
            shelves: { "to-read": 0, "currently-reading": 0, "did-not-finish": 0 },
            shelfItems: 0,
            duplicatesMerged: 0,
            skipped: 0,
            invalidRatings: 0,
            uniqueTags: 0,
            taggedBooks: 0,
            skipReasons: [],
            invalidRatingRows: [],
            duplicateRows: [],
          },
        },
      } as never,
    });
    const emptyPanel = emptyImport.body.slice(
      emptyImport.body.indexOf("data-csv-import-summary"),
      emptyImport.body.indexOf("Preview import"),
    );
    expect(emptyPanel).toContain("border-warning-500 preset-tonal-warning");
    expect(emptyPanel).not.toContain("border-success-500 preset-tonal-success");
  });

  it("resets readingHistory, readingHistoryState, score state, and paged lists after a restore-backup action", async () => {
    const { readFileSync } = await import("node:fs");
    const { resolve } = await import("node:path");
    const pageSource = readFileSync(resolve(process.cwd(), "src/routes/+page.svelte"), "utf8");
    const settingsSource = readFileSync(
      resolve(process.cwd(), "src/lib/components/reader/SettingsView.svelte"),
      "utf8",
    );
    const historySource = readFileSync(
      resolve(process.cwd(), "src/lib/components/reader/ReadingHistoryPanel.svelte"),
      "utf8",
    );

    expect(settingsSource).toContain('{@attach enhance(setPending("restore-backup"))}');
    expect(shouldResetReadingHistoryAfterAction("restore-backup", true)).toBe(true);
    expect(shouldResetReadingHistoryAfterAction("restore-backup", false)).toBe(true);
    expect(pageSource).toMatch(
      /if\s*\(\s*\(\s*actionKey\s*===\s*"sync"\s*&&\s*reloadedWorkspace\s*\)\s*\|\|\s*actionKey\s*===\s*"restore-backup"\s*\)\s*\{\s*resetClientPagination\(\);/s,
    );
    expect(pageSource).toMatch(
      /if\s*\(\s*shouldResetReadingHistoryAfterAction\(\s*actionKey\s*,\s*reloadedWorkspace\s*\)\s*\)\s*\{\s*resetReadingHistory\(\);/s,
    );
    expect(pageSource).toMatch(
      /if\s*\(\s*actionKey\s*===\s*"restore-backup"\s*\)\s*\{[\s\S]*?reconcileServerHistory\(\);/s,
    );
    expect(pageSource).toMatch(
      /function resetReadingHistory\(\)\s*\{[\s\S]*?readingHistoryCacheKey\s*=\s*\{\};/,
    );
    expect(historySource).toMatch(
      /if\s*\(\s*nextCacheKey\s*!==\s*activeCacheKey\s*\)\s*\{[\s\S]*?activeScoreBundle\.controller\.reset\(\);[\s\S]*?readingHistory\s*=\s*entry\.items;[\s\S]*?readingHistoryState\s*=\s*entry\.state\s*===\s*"loading"\s*\?\s*"idle"\s*:\s*entry\.state;/,
    );
  });

  it("invalidates imported DNF shelf cache, guards empty state on errors, and wires live-status fields", async () => {
    const { readFileSync } = await import("node:fs");
    const { resolve } = await import("node:path");
    const pageSource = readFileSync(
      resolve(process.cwd(), "src/routes/+page.svelte"),
      "utf8",
    );

    // invalidateImportedDnfItems aborts in-flight fetch, clears profile cache & error, and reloads if DNF is active
    expect(pageSource).toMatch(
      /function invalidateImportedDnfItems\(\)\s*\{[\s\S]*?importedDnfAbortController\?\.abort\(\);[\s\S]*?importedDnfLoadedProfile\s*=\s*null;[\s\S]*?importedDnfError\s*=\s*"";[\s\S]*?activeView\s*===\s*"decisions"\s*&&\s*decisionFilter\s*===\s*"dnf"[\s\S]*?loadImportedDnfItems\(true\);/,
    );

    // Called from resetReadingHistory, reloadActiveWorkspace, and actionJobCoordinator.refreshDiscoverWorkspace
    expect(pageSource).toMatch(
      /function resetReadingHistory\(\)\s*\{[\s\S]*?readingHistoryCacheKey\s*=\s*\{\};[\s\S]*?invalidateImportedDnfItems\(\);/,
    );
    expect(pageSource).toMatch(
      /async function reloadActiveWorkspace\([\s\S]*?if\s*\(\s*!options\.preserveReadingHistory\s*\)\s*\{\s*resetReadingHistory\(\);\s*\}\s*else\s*\{\s*invalidateImportedDnfItems\(\);\s*\}/,
    );
    expect(pageSource).toMatch(
      /refreshDiscoverWorkspace:\s*async\s*\(\{\s*resetPagination,\s*refreshDecisions\s*\}\)\s*=>\s*\{\s*if\s*\(\s*refreshDecisions\s*\)\s*\{\s*invalidateImportedDnfItems\(\);\s*\}/,
    );

    // Empty-state guard suppresses empty card when importedDnfError is present
    expect(pageSource).toContain(
      'view === "decisions" && decisionFilter === "dnf" && (importedDnfLoading || Boolean(importedDnfError) || filteredImportedDnfItems.length > 0)',
    );

    // Loading, error, and items sections all share the conditional divider spacing class
    const spacingMatches = pageSource.match(
      /class=\{viewVisibleBooks\.length > 0 \? "mt-8 border-t border-surface-300-700\/60 pt-8" : "mt-2"\}/g,
    );
    expect(spacingMatches?.length).toBeGreaterThanOrEqual(3);

    // Both formatRecommendationStatus calls pass imported DNF state
    const liveStatusMatches = pageSource.match(
      /formatRecommendationStatus\(\{[\s\S]*?importedDnfCount:\s*filteredImportedDnfItems\.length,[\s\S]*?importedDnfLoading,[\s\S]*?importedDnfError:\s*Boolean\(importedDnfError\),/g,
    );
    expect(liveStatusMatches).toHaveLength(2);
  });

  it("renders personalized Digest Review picks beyond Discover's first page on ?view=discover&digest=1&digest_period=...", async () => {
    mockPage.url = new URL(
      "http://bookward.test/?view=discover&digest=1&digest_period=2026-W39",
    );
    mockPage.shallow = null;
    const rawData = createPageData();
    rawData.digestReview = {
      requested: true,
      ids: [1, 30],
      books: [
        {
          id: 1,
          recommendation_run_id: "run-digest-2026w39",
          title: "Digest Orbit One",
          author: "Writer One",
          cover_url: null,
          source_url: "https://books.example/1",
          source_id: 1,
          source_name: "Feed A",
          source_enabled: true,
          quality_status: "accepted",
          published_on: "2026-09-01",
          published_kind: "day",
          genres: ["Space Opera"],
          score: 96,
          metadata_confidence: 0.92,
          synopsis: "Personalized top pick",
          explanation: ["Matches rated books"],
          reason: "Matches rated books",
          status: "recommended",
        },
        {
          id: 30,
          recommendation_run_id: "run-digest-2026w39",
          title: "Rank Thirty Digest Gem",
          author: "Writer Thirty",
          cover_url: null,
          source_url: "https://books.example/30",
          source_id: 1,
          source_name: "Feed B",
          source_enabled: true,
          quality_status: "accepted",
          published_on: "2026-09-15",
          published_kind: "day",
          genres: ["Xenolinguistics"],
          score: 89,
          metadata_confidence: 0.9,
          synopsis: "Ranked outside top 24",
          explanation: ["Shared subject affinity"],
          reason: "Shared subject affinity",
          status: "recommended",
        },
      ] as never,
    };

    const data = await load({
      url: mockPage.url,
      data: rawData as never,
    } as never);

    const { body } = render(Page, {
      props: {
        data: data as never,
        form: null,
      },
    });

    expect(body).toContain("Digest Orbit One");
    expect(body).toContain("Rank Thirty Digest Gem");
  });

  it(
    "emits per-item run_ids for mixed Digest Review batch selections and avoids duplicate librarr_import browser telemetry",
    async () => {
      const baseData = createPageData();
      const domData = {
        ...baseData,
        hydrated: {
          discover: false,
          saved: true,
          decisions: false,
          history: false,
        },
        profile: {
          ...baseData.profile,
          librar_url: "http://librarr.local:5000",
          librar_connected: 1,
          librarr_url: "http://librarr.local:5000",
          librarr_api_key_set: true,
        },
        books: [
          {
            id: 77,
            recommendation_run_id: "run-shortlist-7777",
            title: "Shortlisted Acquisition Pick",
            author: "Archive Author",
            cover_url: null,
            source_url: "https://books.example/77",
            source_id: 1,
            source_name: "Feed S",
            source_enabled: true,
            quality_status: "accepted",
            published_on: "2026-08-10",
            published_kind: "day",
            genres: ["Science Fiction"],
            score: 92,
            metadata_confidence: 0.91,
            synopsis: "Ready to acquire via Librarr",
            explanation: ["Trusted list"],
            reason: "Trusted list",
            status: "saved",
          },
        ],
        digestReview: {
          requested: true,
          ids: [1, 30, 42],
          books: [
            {
              id: 1,
              recommendation_run_id: "run-digest-1111",
              title: "Digest Pick Alpha",
              author: "Writer Alpha",
              cover_url: null,
              source_url: "https://books.example/1",
              source_id: 1,
              source_name: "Feed A",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "2026-09-01",
              published_kind: "day",
              genres: ["Space Opera"],
              score: 96,
              metadata_confidence: 0.92,
              synopsis: "Alpha synopsis",
              explanation: ["Matches rated books"],
              reason: "Matches rated books",
              status: "recommended",
            },
            {
              id: 30,
              recommendation_run_id: "run-digest-2222",
              title: "Digest Pick Beta",
              author: "Writer Beta",
              cover_url: null,
              source_url: "https://books.example/30",
              source_id: 1,
              source_name: "Feed B",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "2026-09-15",
              published_kind: "day",
              genres: ["Xenolinguistics"],
              score: 88,
              metadata_confidence: 0.9,
              synopsis: "Beta synopsis",
              explanation: ["Matches rated books"],
              reason: "Matches rated books",
              status: "recommended",
            },
            {
              id: 42,
              recommendation_run_id: "",
              title: "Legacy Unattributed Pick",
              author: "Writer Gamma",
              cover_url: null,
              source_url: "https://books.example/42",
              source_id: 1,
              source_name: "Feed C",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "2026-09-20",
              published_kind: "day",
              genres: ["Fantasy"],
              score: 84,
              metadata_confidence: 0.88,
              synopsis: "Unattributed synopsis",
              explanation: ["Trusted list"],
              reason: "Trusted list",
              status: "recommended",
            },
          ],
        },
      };

      const bundle = await compileSvelteClientBundle({
        entryFile: "src/routes/__digest_provenance_entry.ts",
        files: {
          "src/routes/__digest_provenance_entry.ts": `
            import { mount } from 'svelte';
            import { page } from '$app/state';
            import Page from './+page.svelte';

            window.__recordedRequests = [];
            window.fetch = async (input, init = {}) => {
              const url = typeof input === 'string' ? input : input.url;
              const method = (init.method || 'GET').toUpperCase();
              const rawBody = typeof init.body === 'string' ? init.body : null;
              window.__recordedRequests.push({ url, method, body: rawBody });
              if (url.includes('/api/librarr/search/stream')) {
                return new Response(null, { status: 404 });
              }
              if (url.includes('/api/librarr/search')) {
                const isDigestPick = url.includes('Digest+Pick+Alpha') || url.includes('Digest%20Pick%20Alpha');
                return new Response(
                  JSON.stringify({
                    results: [
                      isDigestPick
                        ? {
                            id: 'remote-book-1',
                            title: 'Digest Pick Alpha',
                            author: 'Writer Alpha',
                            format: 'audiobook',
                            score: 97,
                          }
                        : {
                            id: 'remote-book-77',
                            title: 'Shortlisted Acquisition Pick',
                            author: 'Archive Author',
                            format: 'audiobook',
                            score: 95,
                          },
                    ],
                  }),
                  { status: 200, headers: { 'content-type': 'application/json' } },
                );
              }
              if (url.includes('/api/librarr/download')) {
                return new Response(
                  JSON.stringify({ message: 'Sent to Librarr', status: 'imported' }),
                  { status: 200, headers: { 'content-type': 'application/json' } },
                );
              }
              return new Response('{}', {
                status: 202,
                headers: { 'content-type': 'application/json' },
              });
            };
            navigator.sendBeacon = (url, data) => {
              window.__recordedRequests.push({
                url: String(url),
                method: 'BEACON',
                body: typeof data === 'string' ? data : null,
              });
              return true;
            };

            const initialUrl = new URL('http://bookward.test/?view=discover&digest=1&digest_period=2026-W39');
            window.history.replaceState({}, '', initialUrl.toString());
            page.url = initialUrl;
            page.data = ${JSON.stringify(domData)};
            mount(Page, {
              target: document.getElementById('app'),
              props: { data: page.data, form: null },
            });
          `,
        },
      });

      const session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
      try {
        await session.loadBundle(bundle);
        const batchInputs = await session.evaluate<{
          ids: string[];
          runIds: string[];
          scalarRunIds: string[];
        }>(`
          (async () => {
            const checkboxes = Array.from(
              document.querySelectorAll('input[type="checkbox"][aria-label*="Select "]'),
            );
            for (const box of checkboxes) {
              box.click();
            }
            await new Promise((r) => setTimeout(r, 50));
            const form = document.querySelector('form[action="?/shortlistBulk"]');
            if (!form) throw new Error('shortlistBulk form not rendered');
            return {
              ids: Array.from(form.querySelectorAll('input[name="ids"]')).map((el) => el.value),
              runIds: Array.from(form.querySelectorAll('input[name="run_ids"]')).map((el) => el.value),
              scalarRunIds: Array.from(form.querySelectorAll('input[name="run_id"]')).map((el) => el.value),
            };
          })()
        `);

        expect(batchInputs.ids).toEqual(["1", "30", "42"]);
        expect(batchInputs.runIds).toEqual([
          "1:run-digest-1111",
          "30:run-digest-2222",
        ]);
        expect(batchInputs.scalarRunIds).toEqual([]);

        const librarrRequests = await session.evaluate<
          Array<{ url: string; method: string; body: string | null }>
        >(`
          (async () => {
            const digestSearchTrigger = document.querySelector(
              'button[aria-label="Find: Digest Pick Alpha by Writer Alpha"]',
            );
            if (!digestSearchTrigger) throw new Error('Digest Librarr search trigger not found');
            digestSearchTrigger.click();
            let digestAddBtn = null;
            for (let i = 0; i < 40; i++) {
              digestAddBtn = document.querySelector(
                'button[aria-label="Add Digest Pick Alpha to Librarr"]',
              );
              if (digestAddBtn) break;
              await new Promise((r) => setTimeout(r, 20));
            }
            if (!digestAddBtn) throw new Error('Digest Librarr Add button not found');
            digestAddBtn.click();
            await new Promise((r) => setTimeout(r, 120));

            const shortlistNav = Array.from(document.querySelectorAll('button')).find((btn) =>
              (btn.textContent || '').includes('Shortlist'),
            );
            if (!shortlistNav) throw new Error('Shortlist nav button not found');
            shortlistNav.click();
            await new Promise((r) => setTimeout(r, 100));

            const searchTrigger = document.querySelector(
              'button[aria-label="Find: Shortlisted Acquisition Pick by Archive Author"]',
            );
            if (!searchTrigger) throw new Error('Shortlist Librarr search trigger not found');
            searchTrigger.click();
            let addBtn = null;
            for (let i = 0; i < 40; i++) {
              addBtn = document.querySelector(
                'button[aria-label="Add Shortlisted Acquisition Pick to Librarr"]',
              );
              if (addBtn) break;
              await new Promise((r) => setTimeout(r, 20));
            }
            if (!addBtn) throw new Error('Librarr Add button not found');
            addBtn.click();
            await new Promise((r) => setTimeout(r, 100));

            window.dispatchEvent(new Event('pagehide'));
            await new Promise((r) => setTimeout(r, 1200));
            return window.__recordedRequests;
          })()
        `);

        expect(
          librarrRequests.filter((req) => req.url.includes("/api/overview")),
        ).toEqual([]);
        const downloads = librarrRequests.filter((req) =>
          req.url.includes("/api/librarr/download"),
        );
        expect(downloads).toHaveLength(2);
        expect(JSON.parse(String(downloads[0].body))).toMatchObject({
          candidate_id: 1,
          run_id: "run-digest-1111",
        });
        const shortlistDownloadPayload = JSON.parse(String(downloads[1].body)) as Record<
          string,
          unknown
        >;
        expect(shortlistDownloadPayload.candidate_id).toBe(77);
        expect(shortlistDownloadPayload).not.toHaveProperty("run_id");

        const telemetryEvents = librarrRequests
          .filter((req) => req.url.includes("/api/telemetry/events") && req.body)
          .flatMap((req) => {
            const parsed = JSON.parse(String(req.body)) as {
              events?: Array<{ event_type?: string }>;
            };
            return parsed.events ?? [];
          });
        expect(
          telemetryEvents.filter((ev) => ev.event_type === "librarr_import"),
        ).toEqual([]);
      } finally {
        await session.close();
      }
    },
    30_000,
  );

  it("renders Librarr disconnect and embedding key clear controls only when configured and restores Set up Librarr when disconnected", async () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;
    const disconnectedData = await load({
      url: mockPage.url,
      data: createPageData() as never,
    } as never);

    const disconnectedSettings = render(Page, {
      props: {
        data: disconnectedData as never,
        form: null,
      },
    }).body;
    expect(disconnectedSettings).not.toContain("Disconnect Librarr");
    expect(disconnectedSettings).not.toContain("Clear saved embedding API key");

    const configuredRaw = createPageData();
    configuredRaw.profile.librar_url = "http://librarr:5050";
    configuredRaw.profile.librar_connected = 1;
    configuredRaw.profile.librarr_url = "http://librarr:5050";
    configuredRaw.profile.librarr_api_key_set = true;
    configuredRaw.profile.embedding_api_key_set = true;
    const configuredData = await load({
      url: mockPage.url,
      data: configuredRaw as never,
    } as never);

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
    const disconnectedShortlistRaw = createPageData();
    disconnectedShortlistRaw.books = [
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
    const disconnectedShortlistData = await load({
      url: mockPage.url,
      data: disconnectedShortlistRaw as never,
    } as never);

    const disconnectedShortlist = render(Page, {
      props: {
        data: disconnectedShortlistData as never,
        form: null,
      },
    }).body;
    expect(disconnectedShortlist).toContain("Details for ");
    expect(disconnectedShortlist).not.toContain("Find in Librarr");
    expect(disconnectedShortlist).toContain("Imported Book");
  });

  it("forces Settings recovery mode on /, disables library views and non-recovery actions, and renders available snapshots", async () => {
    const fenceDetail =
      "Profile database is unavailable because an interrupted restore has not been recovered. Restore a valid backup or ask an administrator to clear the restore journal.";
    mockPage.url = new URL("http://bookward.test/");
    mockPage.shallow = null;

    const fencedRaw = {
      ...createPageData(),
      restoreFenced: true,
      restoreFenceDetail: fenceDetail,
      backupStatus: {
        ...createPageData().backupStatus,
        last_error: "That backup is no longer available.",
        backups: [
          {
            id: "bookward-20261128T120000Z-a1b2c3d4",
            created_at: "2026-11-28T12:00:00Z",
            size_bytes: 65536,
          },
        ],
      },
    };
    const fencedData = await load({
      url: mockPage.url,
      data: fencedRaw as never,
    } as never);

    const { body } = render(Page, {
      props: {
        data: fencedData as never,
        form: null,
      },
    });

    expect(body).toContain('data-view="settings"');
    expect(body).toContain("Recovery mode");
    expect(body).toContain(fenceDetail);
    expect(body).toContain("That backup is no longer available.");
    expect(body).toContain("Restore selected backup");
    expect(body).toContain('value="bookward-20261128T120000Z-a1b2c3d4"');
    expect(body).toContain('data-recovery-locked="true"');
    expect(body).not.toContain("Find your next favorite.");
    expect(body).not.toContain('aria-label="Refresh recommendations"');
    // Library nav buttons have disabled="" while Settings has aria-current="page" and no disabled="".
    const primaryNavMatch = body.match(
      /<nav[^>]*aria-label="Primary navigation"[^>]*>([\s\S]*?)<\/nav>/,
    );
    expect(primaryNavMatch).not.toBeNull();
    const navButtons = primaryNavMatch![1]!.split("<button").slice(1);
    expect(navButtons).toHaveLength(5);
    const settingsBtn = navButtons.find((chunk) => chunk.includes("<span>Settings</span>"));
    const discoverBtn = navButtons.find((chunk) => chunk.includes("<span>Discover</span>"));
    const shortlistBtn = navButtons.find((chunk) => chunk.includes("<span>Shortlist</span>"));
    expect(discoverBtn).toContain('disabled=""');
    expect(shortlistBtn).toContain('disabled=""');
    expect(settingsBtn).toContain('aria-current="page"');
    expect(settingsBtn).not.toContain('disabled=""');
  });

  it("explains the interrupted restore and directs readers to an administrator when zero valid snapshots exist", async () => {
    const fenceDetail =
      "Profile database is unavailable because an interrupted restore has not been recovered. Restore a valid backup or ask an administrator to clear the restore journal.";
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;

    const fencedEmptyRaw = {
      ...createPageData(),
      restoreFenced: true,
      restoreFenceDetail: fenceDetail,
      backupStatus: {
        ...createPageData().backupStatus,
        last_error: fenceDetail,
        backups: [],
      },
    };
    const fencedEmptyData = await load({
      url: mockPage.url,
      data: fencedEmptyRaw as never,
    } as never);

    const { body } = render(Page, {
      props: {
        data: fencedEmptyData as never,
        form: null,
      },
    });

    expect(body).toContain(fenceDetail);
    expect(body).toContain(
      "No valid backup snapshots are available after the interrupted restore. Ask the host operator to clear the restore journal",
    );
    expect(body).not.toContain("Create a backup before using restore.");
  });

  it("renders OPML import, export, profile guard, and skip reasons in ?view=sources", async () => {
    mockPage.url = new URL("http://bookward.test/?view=sources");
    mockPage.shallow = null;
    const data = await load({
      url: mockPage.url,
      data: createPageData() as never,
    } as never);

    const { body } = render(Page, {
      props: {
        data: data as never,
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

  it("renders an In progress notice and keeps the header refresh button disabled when a sync form action is still running", () => {
    mockPage.url = new URL("http://bookward.test/");
    mockPage.shallow = null;

    const { body } = render(Page, {
      props: {
        data: createPageData() as never,
        form: {
          message: "Refresh is still running (550e8400).",
          job_id: "550e8400-e29b-41d4-a716-446655440000",
          pending: true,
        } as never,
      },
    });

    expect(body).toContain("In progress");
    expect(body).toContain("Refresh is still running (550e8400).");
    expect(body).not.toContain("All set");
    expect(body).toMatch(
      /<button[^>]*aria-disabled="true"[^>]*aria-label="Refresh recommendations"[^>]*aria-busy="true"/,
    );
  });

  it("shows cold-start setup guidance with import and source actions on empty Discover when readCount is 0 and no prior decisions exist", () => {
    mockPage.url = new URL("http://bookward.test/");
    mockPage.shallow = null;

    const { body } = render(Page, {
      props: {
        data: {
          ...createPageData(),
          readCount: 0,
          priorDecisionCount: 0,
          preparation: { active: false, scanning: false, scoring: false },
        } as never,
        form: null,
      },
    });

    expect(body).toContain("Set up your recommendations");
    expect(body).toContain("Import reading history");
    expect(body).toContain("Manage sources");
    expect(body).toContain("Scan feeds");
    expect(body).not.toContain("You are all caught up");
  });

  it("shows background preparation states for feed scans and catalog rescoring on empty Discover", () => {
    mockPage.url = new URL("http://bookward.test/");
    mockPage.shallow = null;

    const scanRender = render(Page, {
      props: {
        data: {
          ...createPageData(),
          readCount: 0,
          priorDecisionCount: 0,
          preparation: { active: true, scanning: true, scoring: false },
        } as never,
        form: null,
      },
    });
    expect(scanRender.body).toContain("Scanning starter feeds");
    expect(scanRender.body).toContain("Import reading history");
    expect(scanRender.body).toContain("Manage sources");
    expect(scanRender.body).not.toContain("You are all caught up");

    const scoreRender = render(Page, {
      props: {
        data: {
          ...createPageData(),
          readCount: 0,
          priorDecisionCount: 0,
          preparation: { active: true, scanning: false, scoring: true },
        } as never,
        form: null,
      },
    });
    expect(scoreRender.body).toContain("Preparing recommendations");
    expect(scoreRender.body).not.toContain("You are all caught up");
  });

  it("displays 'You are all caught up' on empty Discover only when reads or prior candidate decisions exist", () => {
    mockPage.url = new URL("http://bookward.test/");
    mockPage.shallow = null;

    const withReads = render(Page, {
      props: {
        data: {
          ...createPageData(),
          readCount: 12,
          priorDecisionCount: 0,
          preparation: { active: false, scanning: false, scoring: false },
        } as never,
        form: null,
      },
    });
    expect(withReads.body).toContain("You are all caught up");
    expect(withReads.body).toContain("Refresh recommendations");

    const withPriorDecisionsOnly = render(Page, {
      props: {
        data: {
          ...createPageData(),
          readCount: 0,
          priorDecisionCount: 3,
          preparation: { active: false, scanning: false, scoring: false },
        } as never,
        form: null,
      },
    });
    expect(withPriorDecisionsOnly.body).toContain("You are all caught up");
    expect(withPriorDecisionsOnly.body).toContain("Refresh recommendations");
  });

  it("renders #csv-import-settings in Settings without duplicating CSV or RSS import forms on Discover", async () => {
    mockPage.url = new URL("http://bookward.test/");
    mockPage.shallow = null;
    const discoverData = await load({
      url: mockPage.url,
      data: {
        ...createPageData(),
        readCount: 0,
        priorDecisionCount: 0,
        preparation: { active: false, scanning: false, scoring: false },
      } as never,
    } as never);
    const discoverRender = render(Page, {
      props: {
        data: discoverData as never,
        form: null,
      },
    });
    expect(discoverRender.body).not.toContain('action="?/importCsv"');
    expect(discoverRender.body).not.toContain('action="?/configureGoodreads"');

    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;
    const settingsData = await load({
      url: mockPage.url,
      data: createPageData() as never,
    } as never);
    const settingsRender = render(Page, {
      props: {
        data: settingsData as never,
        form: null,
      },
    });
    expect(settingsRender.body).toContain('id="csv-import-settings"');
    expect(settingsRender.body).toContain('action="?/importCsv"');
    expect(settingsRender.body).toContain(
      'accept=".csv,.tsv,.txt,.json,.db,.bib,.ris,text/csv,text/tab-separated-values,text/plain,application/json,application/x-sqlite3,application/vnd.sqlite3,application/x-bibtex,application/x-research-info-systems"',
    );
    expect(settingsRender.body).not.toContain('id="epub-import-file"');
    expect(settingsRender.body).not.toContain("application/epub+zip");
    expect(settingsRender.body).toContain(
      "plain-text <code>.txt</code> TSV exports",
    );
  });

  it("renders SSR pending action notices as 'In progress' and marks matching header and Settings controls busy", async () => {
    mockPage.url = new URL("http://bookward.test/");
    mockPage.shallow = null;
    const discoverData = await load({
      url: mockPage.url,
      data: createPageData() as never,
    } as never);
    const pendingSyncRender = render(Page, {
      props: {
        data: discoverData as never,
        form: {
          pending: true,
          message: "Refresh is still running. Recommendations will update automatically.",
          job_id: "00000000-0000-4000-8000-000000000001",
        } as never,
      },
    });
    expect(pendingSyncRender.body).toContain("In progress");
    expect(pendingSyncRender.body).toContain(
      "Refresh is still running. Recommendations will update automatically.",
    );
    expect(pendingSyncRender.body).toMatch(
      /aria-label="Refresh recommendations"[^>]*aria-busy="true"|disabled[^>]*aria-label="Refresh recommendations"[^>]*aria-busy="true"/,
    );

    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;
    const rawSettings = createPageData();
    rawSettings.profile.digest.channels = ["discord"];
    rawSettings.profile.digest.discord_webhook_set = true;
    const settingsData = await load({
      url: mockPage.url,
      data: rawSettings as never,
    } as never);
    const pendingDiscordRender = render(Page, {
      props: {
        data: settingsData as never,
        form: {
          pending: true,
          message: "Sending Discord test…",
          job_id: "00000000-0000-4000-8000-000000000002",
        } as never,
      },
    });
    expect(pendingDiscordRender.body).toContain("In progress");
    expect(pendingDiscordRender.body).toContain("Sending Discord test…");
    expect(pendingDiscordRender.body).toContain("Send discord test");
    expect(pendingDiscordRender.body).toMatch(
      /action="\?\/sendDigestTest"[\s\S]*?disabled[\s\S]*?aria-busy="true"[\s\S]*?Send discord test/,
    );
  });

  it("renders accessible loading states and exact server shortlist badge counts for unhydrated views without flashing false empty states", async () => {
    const unhydratedBase = () => ({
      ...createPageData(),
      books: [],
      decisions: [],
      history: [],
      shortlistCount: 7,
      hydrated: {
        discover: false,
        saved: false,
        decisions: false,
        history: false,
      },
    });

    mockPage.url = new URL("http://bookward.test/?view=discover");
    mockPage.shallow = null;
    const discoverSsr = render(Page, {
      props: {
        data: (await load({ url: mockPage.url, data: unhydratedBase() as never } as never)) as never,
        form: null,
      },
    }).body;
    expect(discoverSsr).toContain("Loading recommendations…");
    expect(discoverSsr).toContain('aria-busy="true"');
    expect(discoverSsr).not.toContain("Set up your recommendations");
    expect(discoverSsr).not.toContain("You are all caught up");
    expect(discoverSsr).toContain(">7<");

    mockPage.url = new URL("http://bookward.test/?view=saved");
    mockPage.shallow = null;
    const savedSsr = render(Page, {
      props: {
        data: (await load({ url: mockPage.url, data: unhydratedBase() as never } as never)) as never,
        form: null,
      },
    }).body;
    expect(savedSsr).toContain("Loading your shortlist…");
    expect(savedSsr).not.toContain("Your shortlist is empty");
    expect(savedSsr).toContain(">7<");

    mockPage.url = new URL("http://bookward.test/?view=decisions");
    mockPage.shallow = null;
    const decisionsSsr = render(Page, {
      props: {
        data: (await load({ url: mockPage.url, data: unhydratedBase() as never } as never)) as never,
        form: null,
      },
    }).body;
    expect(decisionsSsr).toContain("Loading past decisions…");
    expect(decisionsSsr).not.toContain("No past decisions");
    expect(decisionsSsr).toContain(">7<");

    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;
    const settingsSsr = render(Page, {
      props: {
        data: (await load({ url: mockPage.url, data: unhydratedBase() as never } as never)) as never,
        form: null,
      },
    }).body;
    expect(settingsSsr).toContain("Loading recent reads…");
    expect(settingsSsr).not.toContain("No read books imported yet");
    expect(settingsSsr).toContain(">7<");
  });

  it("renders neutral continuation cards and load-more controls instead of false empty states during SSR when recommendations_has_more or decisions_has_more is true", async () => {
    mockPage.url = new URL("http://bookward.test/");
    mockPage.shallow = null;
    const discoverPagedSsr = render(Page, {
      props: {
        data: (await load({
          url: mockPage.url,
          data: {
            ...createPageData(),
            books: [],
            recommendations_has_more: true,
            readCount: 12,
            priorDecisionCount: 4,
            preparation: { active: false, scanning: false, scoring: false },
          } as never,
        } as never)) as never,
        form: null,
      },
    }).body;
    expect(discoverPagedSsr).toContain("More recommendations available");
    expect(discoverPagedSsr).toContain("Load more");
    expect(discoverPagedSsr).not.toContain("You are all caught up");
    expect(discoverPagedSsr).not.toContain("Set up your recommendations");

    mockPage.url = new URL("http://bookward.test/?view=decisions");
    mockPage.shallow = null;
    const decisionsAllPagedSsr = render(Page, {
      props: {
        data: (await load({
          url: mockPage.url,
          data: {
            ...createPageData(),
            decisions: [],
            decisions_has_more: true,
            decision_slice: {
              status: "waiting",
              items: [],
              has_more: true,
            },
          } as never,
        } as never)) as never,
        form: null,
      },
    }).body;
    expect(decisionsAllPagedSsr).toContain("More past decisions available");
    expect(decisionsAllPagedSsr).toContain("Load more decisions");
    expect(decisionsAllPagedSsr).not.toContain("No past decisions");

    mockPage.url = new URL("http://bookward.test/?view=decisions&filter=waiting");
    mockPage.shallow = null;
    const deferredPagedSsr = render(Page, {
      props: {
        data: (await load({
          url: mockPage.url,
          data: {
            ...createPageData(),
            decisions: [],
            decisions_has_more: true,
            decision_slice: {
              status: "waiting",
              items: [],
              has_more: true,
            },
          } as never,
        } as never)) as never,
        form: null,
      },
    }).body;
    expect(deferredPagedSsr).toContain("More waiting books available");
    expect(deferredPagedSsr).toContain("Load more decisions");
    expect(deferredPagedSsr).not.toContain("No books are waiting");

    mockPage.url = new URL("http://bookward.test/?view=decisions&filter=rejected");
    mockPage.shallow = null;
    const rejectedPagedSsr = render(Page, {
      props: {
        data: (await load({
          url: mockPage.url,
          data: {
            ...createPageData(),
            decisions: [],
            decisions_has_more: true,
            decision_slice: {
              status: "rejected",
              items: [],
              has_more: true,
            },
          } as never,
        } as never)) as never,
        form: null,
      },
    }).body;
    expect(rejectedPagedSsr).toContain("More passed books available");
    expect(rejectedPagedSsr).toContain("Load more decisions");
    expect(rejectedPagedSsr).not.toContain("No passed books");
  });

  it(
    "does not steal focus to card #1 on passive Discover scroll pagination and keeps focused pagination controls in view when InlineAlert mounts",
    async () => {
      mockPage.url = new URL("http://bookward.test/");
      mockPage.shallow = null;
      const rawData = createPageData();
      rawData.books = [
        {
          id: 1,
          recommendation_run_id: "run-1",
          title: "First Discover Book",
          author: "Writer One",
          cover_url: null,
          source_url: "https://books.example/1",
          source_id: 1,
          source_name: "Feed",
          source_enabled: true,
          quality_status: "accepted",
          published_on: "2026-09-15",
          published_kind: "day",
          genres: ["Sci-Fi"],
          score: 91,
          metadata_confidence: 0.9,
          synopsis: "First synopsis",
          explanation: ["Matches rated books"],
          reason: "Matches rated books",
          status: "recommended",
        },
        {
          id: 2,
          recommendation_run_id: "run-1",
          title: "Second Discover Book",
          author: "Writer Two",
          cover_url: null,
          source_url: "https://books.example/2",
          source_id: 1,
          source_name: "Feed",
          source_enabled: true,
          quality_status: "accepted",
          published_on: "2026-09-16",
          published_kind: "day",
          genres: ["Fantasy"],
          score: 89,
          metadata_confidence: 0.9,
          synopsis: "Second synopsis",
          explanation: ["Matches rated books"],
          reason: "Matches rated books",
          status: "recommended",
        },
      ] as never;
      rawData.recommendations_has_more = true;
      const domData = await load({
        url: mockPage.url,
        data: rawData as never,
      } as never);

      const bundle = await compileSvelteClientBundle({
        entryFile: "src/routes/__passive_pagination_focus_entry.ts",
        includeTailwindAndLayoutCss: false,
        files: {
          "src/routes/__passive_pagination_focus_entry.ts": `
            import { mount } from 'svelte';
            import Page from './+page.svelte';
            import { page } from '$app/state';

            const styleEl = document.createElement('style');
            styleEl.textContent = 'body { margin: 0; } [data-book-card] { min-height: 420px; display: block; } [role="alert"] { min-height: 140px; display: block; }';
            document.head.appendChild(styleEl);

            let releaseRecommendations = null;
            window.__paginationFetchCount = 0;
            window.__releaseRecommendations = () => {
              if (releaseRecommendations) {
                const resolve = releaseRecommendations;
                releaseRecommendations = null;
                resolve();
              }
            };

            let sentinelCallback = null;
            window.__triggerSentinelIntersect = () => {
              if (sentinelCallback) {
                sentinelCallback([{ isIntersecting: true, intersectionRatio: 1 }]);
              }
            };
            window.IntersectionObserver = class {
              constructor(cb) {
                sentinelCallback = cb;
              }
              observe() {}
              unobserve() {}
              disconnect() {}
            };

            window.__nextRecommendationsPayload = null;
            window.fetch = async (input) => {
              const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
              if (url.includes('/api/recommendations')) {
                window.__paginationFetchCount += 1;
                await new Promise((resolve) => {
                  releaseRecommendations = resolve;
                });
                if (window.__nextRecommendationsPayload) {
                  const payload = window.__nextRecommendationsPayload;
                  window.__nextRecommendationsPayload = null;
                  return new Response(JSON.stringify(payload), {
                    status: 200,
                    headers: { 'content-type': 'application/json' },
                  });
                }
                return new Response(JSON.stringify({ detail: 'Not found' }), {
                  status: 404,
                  headers: { 'content-type': 'application/json' },
                });
              }
              return new Response('{}', {
                status: 202,
                headers: { 'content-type': 'application/json' },
              });
            };
            navigator.sendBeacon = () => true;

            const initialUrl = new URL('http://bookward.test/');
            window.history.replaceState({}, '', initialUrl.toString());
            page.url = initialUrl;
            page.data = ${JSON.stringify(domData)};
            mount(Page, {
              target: document.getElementById('app'),
              props: { data: page.data, form: null },
            });
          `,
        },
      });

      const session = await CdpBrowserSession.launch({ width: 320, height: 568 });
      try {
        await session.loadBundle(bundle);
        const focusResult = await session.evaluate<{
          fetchCount: number;
          activeAfterBodyStart: string;
          activeAfterFocusWrapToBody: string;
          tryAgainFocusedAfterAlert: boolean;
          tryAgainVisibleAfterAlert: boolean;
          activeAfterExplicitButtonUnmount: string;
        }>(`
          (async () => {
            await new Promise((r) => setTimeout(r, 25));

            // Case 1: passive sentinel fires while focus is already on document.body.
            document.activeElement?.blur?.();
            window.__triggerSentinelIntersect();
            await new Promise((r) => setTimeout(r, 15));
            window.__releaseRecommendations();
            await new Promise((r) => setTimeout(r, 30));
            const activeAfterBodyStart = document.activeElement?.tagName ?? 'NONE';

            // Clear error by switching away and back to Discover, then focus card #2, trigger passive sentinel,
            // and blur to document.body (simulating Tab wrap at bottom of document) before fetch settles.
            const settingsBtn = Array.from(document.querySelectorAll('header nav button')).find((b) =>
              (b.textContent ?? '').includes('Settings'),
            );
            const discoverBtn = Array.from(document.querySelectorAll('header nav button')).find((b) =>
              (b.textContent ?? '').includes('Discover'),
            );
            settingsBtn?.click();
            await new Promise((r) => setTimeout(r, 20));
            discoverBtn?.click();
            await new Promise((r) => setTimeout(r, 20));

            const secondCardPass = document.querySelector('[data-book-card="2"] [data-card-action="pass"]');
            secondCardPass?.focus();
            window.__triggerSentinelIntersect();
            await new Promise((r) => setTimeout(r, 15));
            document.activeElement?.blur?.();
            window.__releaseRecommendations();
            await new Promise((r) => setTimeout(r, 30));
            const activeAfterFocusWrapToBody = document.activeElement?.tagName ?? 'NONE';

            // Case 3: passive sentinel starts while focusing Card #2, then user Tabs onto Load more at bottom edge
            // of viewport before fetch fails and mounts InlineAlert above the focused button.
            settingsBtn?.click();
            await new Promise((r) => setTimeout(r, 20));
            discoverBtn?.click();
            await new Promise((r) => setTimeout(r, 20));

            secondCardPass?.focus();
            window.__triggerSentinelIntersect();
            await new Promise((r) => setTimeout(r, 15));
            const footerBtn = document.querySelector('[data-pagination-footer] button');
            footerBtn?.focus({ preventScroll: true });
            if (footerBtn) {
              const preRect = footerBtn.getBoundingClientRect();
              window.scrollTo(0, Math.max(0, window.scrollY + preRect.bottom - window.innerHeight));
            }
            window.__releaseRecommendations();
            await new Promise((r) => setTimeout(r, 30));
            const postRect = footerBtn?.getBoundingClientRect();
            const tryAgainFocusedAfterAlert = document.activeElement === footerBtn;
            const tryAgainVisibleAfterAlert = Boolean(
              postRect && postRect.top >= 0 && postRect.bottom <= window.innerHeight,
            );

            // Case 4: user focuses and clicks Try again; response returns book #3 with has_more=false,
            // unmounting the footer button and handing focus to newly loaded card #3 rather than card #1.
            window.__nextRecommendationsPayload = {
              items: [
                {
                  id: 3,
                  recommendation_run_id: 'run-1',
                  title: 'Third Discover Book',
                  author: 'Writer Three',
                  cover_url: null,
                  source_url: 'https://books.example/3',
                  source_id: 1,
                  source_name: 'Feed',
                  source_enabled: true,
                  quality_status: 'accepted',
                  published_on: '2026-09-17',
                  published_kind: 'day',
                  genres: ['Mystery'],
                  score: 87,
                  metadata_confidence: 0.9,
                  synopsis: 'Third synopsis',
                  explanation: ['Matches rated books'],
                  reason: 'Matches rated books',
                  status: 'recommended',
                },
              ],
              has_more: false,
            };
            const tryAgainBtn = Array.from(document.querySelectorAll('main button')).find(
              (b) => (b.textContent ?? '').trim() === 'Try again',
            );
            tryAgainBtn?.focus();
            tryAgainBtn?.click();
            await new Promise((r) => setTimeout(r, 15));
            window.__releaseRecommendations();
            await new Promise((r) => setTimeout(r, 30));
            const activeEl = document.activeElement;
            const activeCard = activeEl?.closest?.('[data-book-card]')?.getAttribute('data-book-card') ?? 'NONE';
            const activeAction = activeEl?.getAttribute?.('data-card-action') ?? 'NONE';
            const activeAfterExplicitButtonUnmount = activeCard + ':' + activeAction;

            return {
              fetchCount: window.__paginationFetchCount,
              activeAfterBodyStart,
              activeAfterFocusWrapToBody,
              tryAgainFocusedAfterAlert,
              tryAgainVisibleAfterAlert,
              activeAfterExplicitButtonUnmount,
            };
          })()
        `);

        expect(focusResult.fetchCount).toBe(4);
        expect(focusResult.activeAfterBodyStart).toBe("BODY");
        expect(focusResult.activeAfterFocusWrapToBody).toBe("BODY");
        expect(focusResult.tryAgainFocusedAfterAlert).toBe(true);
        expect(focusResult.tryAgainVisibleAfterAlert).toBe(true);
        expect(focusResult.activeAfterExplicitButtonUnmount).toBe("3:save");
      } finally {
        await session.close();
      }
    },
    30_000,
  );

  it("renders contextual recovery alerts and existing clear controls for unreadable_secrets in Settings", async () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;

    const raw = createPageData();
    raw.profile.unreadable_secrets = [
      "goodreads_rss_url",
      "librarr_api_key",
      "embedding_api_key",
      "association_google_books_api_key",
      "llm_rerank_api_key",
      "digest_discord_webhook_url",
      "digest_smtp_password",
    ];
    const data = await load({
      url: mockPage.url,
      data: raw as never,
    } as never);
    const { body } = render(Page, {
      props: {
        data: data as never,
        form: null,
      },
    });

    expect(body).toContain(
      "Saved Goodreads RSS feed could not be decrypted with the current encryption key.",
    );
    expect(body).toContain('formaction="?/disconnectGoodreads"');
    expect(body).toContain(
      "Saved Librarr API key could not be decrypted with the current encryption key.",
    );
    expect(body).toContain('formaction="?/disconnectLibrar"');
    expect(body).toContain(
      "Saved embedding API key could not be decrypted with the current encryption key.",
    );
    expect(body).toContain(
      "Saved Google Books API key could not be decrypted with the current encryption key.",
    );
    expect(body).toContain(
      "Saved LLM API key could not be decrypted with the current encryption key.",
    );
    expect(body).toContain(
      "Saved digest delivery credentials could not be decrypted with the current encryption key.",
    );
    expect(body).toContain('name="clearDiscord"');
    expect(body).toContain('name="clearSmtpCredentials"');
  });

  it("says which Google Books key applies and offers the install key to administrators only", async () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;
    const settingsBody = async (role: "admin" | "user") => {
      const raw = createPageData();
      raw.user.role = role;
      const data = await load({ url: mockPage.url, data: raw as never } as never);
      return render(Page, { props: { data: data as never, form: null } }).body;
    };

    const admin = await settingsBody("admin");
    expect(admin).toContain("This profile has no key, so Google Books is not used.");
    expect(admin).toContain("?/configureInstallGoogleBooks");

    const reader = await settingsBody("user");
    expect(reader).toContain("?/configureGoogleBooks");
    expect(reader).not.toContain("?/configureInstallGoogleBooks");
  });

  it("renders deferred provider-outage badge, outage count, and Retry quarantined books callout in Settings alongside paused sweeps", async () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;

    const baseRaw = createPageData();
    const catalogQuality = {
      statuses: [
        { quality_status: "accepted", count: 4 },
        { quality_status: "quarantine", count: 3 },
      ],
      quarantine_outage_count: 3,
      identifiers: { total: 7, with_isbn13: 4, with_catalog_match: 4 },
      flags: { catalog_provider_unavailable: 3 },
      version: "candidate-quality-v4",
      audit: {
        status: "idle",
        active: false,
        mode: "incremental",
        last_mode: "incremental",
        batch_size: 50,
        subbatch_size: 10,
        remaining: 0,
        progress: 1,
        started_at: null as string | null,
        completed_at: "2026-12-05T10:00:00Z" as string | null,
        job_id: null as string | null,
        last_error: null as string | null,
        can_retry: false,
      },
    };
    const idleRaw = {
      ...baseRaw,
      profile: {
        ...baseRaw.profile,
        google_books_api_key_set: false,
      },
      catalogQuality,
    };
    const idleData = await load({
      url: mockPage.url,
      data: idleRaw as never,
    } as never);
    const { body: idleBody } = render(Page, {
      props: {
        data: idleData as never,
        form: null,
      },
    });

    expect(idleBody).toContain("3 deferred");
    expect(idleBody).toMatch(
      /4 accepted · 3 quarantined(?:<!--\[0?-->)? \(3 provider outage\)/,
    );
    expect(idleBody).toContain(
      "Catalog provider outage deferred 3 books. Retry now.",
    );
    expect(idleBody).toContain("Retry quarantined books");
    expect(idleBody).toContain('name="retryQuarantined" value="true"');

    const pausedRaw = {
      ...idleRaw,
      catalogQuality: {
        ...catalogQuality,
        audit: {
          ...catalogQuality.audit,
          status: "paused",
          mode: "full",
          last_mode: "full",
          remaining: 15,
          progress: 0.7,
          last_error: "Catalog sweep paused.",
          can_retry: true,
        },
      },
    };
    const pausedData = await load({
      url: mockPage.url,
      data: pausedRaw as never,
    } as never);
    const { body: pausedBody } = render(Page, {
      props: {
        data: pausedData as never,
        form: null,
      },
    });

    expect(pausedBody).toContain("Paused · 15 left");
    expect(pausedBody).toContain("Full audit paused");
    expect(pausedBody).toMatch(
      /4 accepted · 3 quarantined(?:<!--\[0?-->)? \(3 provider outage\)/,
    );
    expect(pausedBody).toContain("Retry quarantined books");
  });

  it("renders deduplicated Settings Open digest links, hydrates server digestPreview in Discover, and preserves digest mode and selection across tabs until exited", async () => {
    // 1. Settings renders deduplicated Open digest links for every sent weekly edition from digestDeliveries
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;

    const settingsRaw = createPageData() as ReturnType<typeof createPageData> & {
      digestDeliveries?: Array<Record<string, unknown>>;
    };
    settingsRaw.digestDeliveries = [
      {
        id: "deliv-w48-failed",
        period_key: "2026-W48",
        channel: "email",
        status: "failed",
        error: "SMTP timeout",
        updated_at: "2026-11-30 09:02:00",
      },
      {
        id: "deliv-w47-email",
        period_key: "2026-W47",
        channel: "email",
        status: "sent",
        error: null,
        sent_at: "2026-11-28 09:01:00",
      },
      {
        id: "deliv-w47-discord",
        period_key: "2026-W47",
        channel: "discord",
        status: "sent",
        error: null,
        sent_at: "2026-11-28 09:00:00",
      },
      {
        id: "deliv-w46-discord",
        period_key: "2026-W46",
        channel: "discord",
        status: "sent",
        error: null,
        sent_at: "2026-11-21 09:00:00",
      },
    ];
    const settingsData = await load({
      url: mockPage.url,
      data: settingsRaw as never,
    } as never);
    const settingsRender = render(Page, {
      props: { data: settingsData as never, form: null },
    });
    expect(settingsRender.body).toContain("Sent weekly editions");
    expect(settingsRender.body).toContain(
      'href="/?view=discover&amp;digest=1&amp;digest_period=2026-W47"',
    );
    expect(settingsRender.body).toContain(
      'href="/?view=discover&amp;digest=1&amp;digest_period=2026-W46"',
    );
    expect(settingsRender.body).not.toContain(
      "digest_period=2026-W48",
    );
    // 2026-W47 was sent via both Email and Discord -> deduplicated to exactly 1 link.
    const w47Matches = settingsRender.body.match(
      /href="\/\?view=discover&amp;digest=1&amp;digest_period=2026-W47"/g,
    );
    expect(w47Matches).toHaveLength(1);

    const makeBook = (overrides: {
      id: number;
      title: string;
      author: string;
      score: number;
      status: string;
      genres?: string[];
    }) => ({
      id: overrides.id,
      recommendation_run_id: "run-digest-spec",
      title: overrides.title,
      author: overrides.author,
      cover_url: null,
      source_url: `https://books.example/${overrides.id}`,
      source_id: 1,
      source_name: "Feed A",
      source_enabled: true,
      quality_status: "accepted",
      published_on: "2026-10-01",
      published_kind: "day",
      genres: overrides.genres ?? ["Science Fiction"],
      score: overrides.score,
      metadata_confidence: 0.9,
      synopsis: `${overrides.title} synopsis`,
      explanation: ["Matches rated books"],
      reason: "Matches rated books",
      status: overrides.status,
    });

    // 2. Visiting /?view=discover&digest=1 renders server-hydrated digestPreview items (excluding already-sent Discover books)
    mockPage.url = new URL("http://bookward.test/?view=discover&digest=1");
    mockPage.shallow = null;
    const previewRaw = {
      ...createPageData(),
      books: [
        makeBook({
          id: 1,
          title: "Already Sent High Score Pick",
          author: "Old Digest Author",
          score: 96,
          status: "recommended",
        }),
        makeBook({
          id: 2,
          title: "Full Feed Regular Pick",
          author: "Feed Author",
          score: 74,
          status: "recommended",
        }),
      ],
      digestPreview: {
        requested: true,
        ids: [501],
        books: [
          makeBook({
            id: 501,
            title: "Server Filtered Only-New Preview Pick",
            author: "Preview Author",
            score: 88,
            status: "recommended",
          }),
        ],
      },
    };
    const previewRender = render(Page, {
      props: { data: previewRaw as never, form: null },
    });
    expect(previewRender.body).toContain("Server Filtered Only-New Preview Pick");
    expect(previewRender.body).not.toContain("Already Sent High Score Pick");
    expect(previewRender.body).not.toContain("Full Feed Regular Pick");

    // 3. Interactive browser check: preserves digest=1, digest_period, and selectedDigestIds across tabs until View all or Home
    const crossTabData = {
      ...createPageData(),
      books: [
        makeBook({
          id: 90,
          title: "Full Feed Restored Book",
          author: "Catalog Author",
          score: 82,
          status: "recommended",
        }),
        makeBook({
          id: 91,
          title: "Shortlisted Tab Book",
          author: "Saved Author",
          score: 90,
          status: "saved",
        }),
      ],
      hydrated: {
        discover: true,
        saved: true,
        decisions: true,
        history: true,
      },
      digestReview: {
        requested: true,
        ids: [301, 302],
        books: [
          makeBook({
            id: 301,
            title: "Delivered Digest Pick One",
            author: "Digest Writer One",
            score: 92,
            status: "recommended",
          }),
          makeBook({
            id: 302,
            title: "Delivered Digest Pick Two",
            author: "Digest Writer Two",
            score: 89,
            status: "recommended",
          }),
        ],
      },
      digestPreview: {
        requested: false,
        ids: [],
        books: [],
      },
    };

    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__digest_cross_tab_entry.ts",
      files: {
        "src/routes/__digest_cross_tab_entry.ts": `
          import { mount } from 'svelte';
          import { page } from '$app/state';
          import Page from './+page.svelte';

          window.fetch = async () =>
            new Response('{}', {
              status: 200,
              headers: { 'content-type': 'application/json' },
            });
          navigator.sendBeacon = () => true;

          const initialUrl = new URL('http://bookward.test/?view=discover&digest=1&digest_period=2026-W47');
          window.history.replaceState({}, '', initialUrl.toString());
          page.url = initialUrl;
          page.shallow = null;
          page.data = ${JSON.stringify(crossTabData)};
          mount(Page, {
            target: document.getElementById('app'),
            props: { data: page.data, form: null },
          });
        `,
      },
    });

    const session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    try {
      await session.loadBundle(bundle);
      const result = await session.evaluate<{
        savedUrl: string;
        decisionsUrl: string;
        returnedDiscoverUrl: string;
        selectedIdsAfterRoundTrip: string[];
        urlAfterViewAll: string;
        restoredFullFeedVisible: boolean;
        digestBannerAfterViewAll: boolean;
      }>(`
        (async () => {
          const firstCheckbox = document.querySelector(
            'input[type="checkbox"][aria-label*="Select Delivered Digest Pick One"]',
          );
          if (!firstCheckbox) throw new Error('Digest checkbox not found');
          firstCheckbox.click();
          await new Promise((r) => setTimeout(r, 40));

          const clickNav = (label) => {
            const btn = Array.from(document.querySelectorAll('header nav button')).find(
              (el) => (el.textContent || '').includes(label),
            );
            if (!btn) throw new Error('Nav button not found: ' + label);
            btn.click();
          };

          clickNav('Shortlist');
          await new Promise((r) => setTimeout(r, 50));
          const savedUrl = window.location.pathname + window.location.search;

          clickNav('History');
          await new Promise((r) => setTimeout(r, 50));
          const decisionsUrl = window.location.pathname + window.location.search;

          clickNav('Discover');
          await new Promise((r) => setTimeout(r, 50));
          const returnedDiscoverUrl = window.location.pathname + window.location.search;

          const bulkForm = document.querySelector('form[action="?/shortlistBulk"]');
          const selectedIdsAfterRoundTrip = bulkForm
            ? Array.from(bulkForm.querySelectorAll('input[name="ids"]')).map((el) => el.value)
            : [];

          const viewAllBtn = Array.from(document.querySelectorAll('button')).find(
            (el) => (el.textContent || '').trim() === 'View all',
          );
          if (!viewAllBtn) throw new Error('View all button not found');
          viewAllBtn.click();
          await new Promise((r) => setTimeout(r, 60));

          return {
            savedUrl,
            decisionsUrl,
            returnedDiscoverUrl,
            selectedIdsAfterRoundTrip,
            urlAfterViewAll: window.location.pathname + window.location.search,
            restoredFullFeedVisible: (document.body.textContent || '').includes(
              'Full Feed Restored Book',
            ),
            digestBannerAfterViewAll: Boolean(
              document.querySelector('section[aria-label="Digest review"]'),
            ),
          };
        })()
      `);

      expect(result.savedUrl).toBe("/?view=saved&digest=1&digest_period=2026-W47");
      expect(result.decisionsUrl).toBe(
        "/?view=decisions&digest=1&digest_period=2026-W47",
      );
      expect(result.returnedDiscoverUrl).toBe(
        "/?view=discover&digest=1&digest_period=2026-W47",
      );
      expect(result.selectedIdsAfterRoundTrip).toEqual(["301"]);
      expect(result.urlAfterViewAll).toBe("/");
      expect(result.restoredFullFeedVisible).toBe(true);
      expect(result.digestBannerAfterViewAll).toBe(false);
    } finally {
      await session.close();
    }  });
  it("renders the tonal-error recovery alert and keeps Retry failed checks enabled only when eligible quarantined books remain and no audit runs", async () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;

    // 1) Failed recovery run: Needs retry badge, tonal-error alert with sanitized error, and enabled Retry failed checks
    const failedCatalogQuality = {
      statuses: [
        { quality_status: "accepted", count: 4 },
        { quality_status: "quarantine", count: 25 },
      ],
      identifiers: { total: 29, with_isbn13: 4, with_catalog_match: 4 },
      flags: {},
      version: "candidate-quality-v6",
      audit: {
        status: "failed" as const,
        active: false,
        mode: "incremental" as const,
        last_mode: null,
        batch_size: 50,
        subbatch_size: 10,
        remaining: 25,
        quarantined_remaining: 25,
        progress: 0.4,
        started_at: null,
        completed_at: null,
        job_id: "failed-recovery-job",
        last_error: "Job lease expired after maximum attempts",
        can_retry: true,
      },
    };
    const failedData = await load({
      url: mockPage.url,
      data: {
        ...createPageData(),
        catalogQuality: failedCatalogQuality,
      } as never,
    } as never);
    const failedRender = render(Page, {
      props: { data: failedData as never, form: null },
    });
    expect(failedRender.body).toContain("Needs retry");
    expect(failedRender.body).toContain("Incremental audit failed");
    expect(failedRender.body).toContain("25 books remaining");
    expect(failedRender.body).toContain(
      "Job lease expired after maximum attempts",
    );
    expect(failedRender.body).toContain("Retry failed checks");
    expect(failedRender.body).toMatch(
      /<button[^>]*aria-disabled="false"[^>]*>[^<]*(?:<[^>]+>[^<]*)*Retry failed checks\s*<\/button>/,
    );
    expect(failedRender.body).not.toMatch(
      /<button[^>]*\sdisabled(?:=|[\s>])[^>]*>[^<]*(?:<[^>]+>[^<]*)*Retry failed checks\s*<\/button>/,
    );

    // 2) Eligible quarantined books remain with no active/failed audit: Retry failed checks stays enabled without error alert
    const eligibleCatalogQuality = {
      statuses: [
        { quality_status: "accepted", count: 10 },
        { quality_status: "quarantine", count: 8 },
      ],
      identifiers: { total: 18, with_isbn13: 10, with_catalog_match: 10 },
      flags: {},
      version: "candidate-quality-v6",
      audit: {
        status: "complete" as const,
        active: false,
        mode: "incremental" as const,
        last_mode: "incremental" as const,
        batch_size: 50,
        subbatch_size: 10,
        remaining: 0,
        quarantined_remaining: 8,
        progress: 1,
        started_at: null,
        completed_at: "2026-12-01T00:00:00Z",
        job_id: "done-job",
        last_error: null,
        can_retry: false,
      },
    };
    const eligibleData = await load({
      url: mockPage.url,
      data: {
        ...createPageData(),
        catalogQuality: eligibleCatalogQuality,
      } as never,
    } as never);
    const eligibleRender = render(Page, {
      props: { data: eligibleData as never, form: null },
    });
    expect(eligibleRender.body).not.toContain("Incremental audit failed");
    expect(eligibleRender.body).toMatch(
      /<button[^>]*aria-disabled="false"[^>]*>[^<]*(?:<[^>]+>[^<]*)*Retry failed checks\s*<\/button>/,
    );
    expect(eligibleRender.body).not.toMatch(
      /<button[^>]*\sdisabled(?:=|[\s>])[^>]*>[^<]*(?:<[^>]+>[^<]*)*Retry failed checks\s*<\/button>/,
    );

    // 3) Quarantined rows exist only on ineligible/disabled sources (quarantined_remaining === 0) or an audit is running: disabled
    const ineligibleData = await load({
      url: mockPage.url,
      data: {
        ...createPageData(),
        catalogQuality: {
          ...eligibleCatalogQuality,
          audit: {
            ...eligibleCatalogQuality.audit,
            quarantined_remaining: 0,
          },
        },
      } as never,
    } as never);
    const ineligibleRender = render(Page, {
      props: { data: ineligibleData as never, form: null },
    });
    expect(ineligibleRender.body).toMatch(
      /<button[^>]*\sdisabled(?:=|[\s>])[^>]*>[^<]*(?:<[^>]+>[^<]*)*Retry failed checks\s*<\/button>/,
    );

    const runningData = await load({
      url: mockPage.url,
      data: {
        ...createPageData(),
        catalogQuality: {
          ...eligibleCatalogQuality,
          audit: {
            ...eligibleCatalogQuality.audit,
            status: "running" as const,
            active: true,
            quarantined_remaining: 8,
          },
        },
      } as never,
    } as never);
    const runningRender = render(Page, {
      props: { data: runningData as never, form: null },
    });
    expect(runningRender.body).toMatch(
      /<button[^>]*\sdisabled(?:=|[\s>])[^>]*>[^<]*(?:<[^>]+>[^<]*)*Retry failed checks\s*<\/button>/,
    );
  });

  it("scopes embedding form fields by provider mode, populates FastEmbed presets, and renders remote discovery and allowlist guidance", async () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;

    // 1. Local CPU mode: hides Endpoint & API key, locks model to hashing-768, renders Test connection
    const localRaw = createPageData();
    localRaw.profile.embedding_backend = "local";
    localRaw.profile.embedding_model = "hashing-768";
    const localData = await load({
      url: mockPage.url,
      data: localRaw as never,
    } as never);
    const localHtml = render(Page, {
      props: { data: localData as never, form: null },
    }).body;
    const localEmbedForm =
      localHtml.split('id="embedding-settings"')[1]?.split("</form>")[0] ?? "";
    expect(localEmbedForm).toContain('value="hashing-768"');
    expect(localEmbedForm).toContain("readonly");
    expect(localEmbedForm).not.toContain('name="url"');
    expect(localEmbedForm).not.toContain('name="apiKey"');
    expect(localEmbedForm).toContain('formaction="?/testEmbeddings"');
    expect(localEmbedForm).toContain("Test connection");
    expect(localEmbedForm).toContain("Save provider");

    // 2. FastEmbed mode: hides Endpoint & API key, renders Model preset selector
    const fastembedRaw = createPageData();
    fastembedRaw.profile.embedding_backend = "fastembed";
    fastembedRaw.profile.embedding_model = "BAAI/bge-small-en-v1.5";
    const fastembedData = await load({
      url: mockPage.url,
      data: fastembedRaw as never,
    } as never);
    const fastembedHtml = render(Page, {
      props: { data: fastembedData as never, form: null },
    }).body;
    const fastembedForm =
      fastembedHtml.split('id="embedding-settings"')[1]?.split("</form>")[0] ??
      "";
    expect(fastembedForm).toContain("Model preset");
    expect(fastembedForm).toContain("BAAI/bge-base-en-v1.5");
    expect(fastembedForm).not.toContain('name="url"');
    expect(fastembedForm).not.toContain('name="apiKey"');

    // 3. Remote Ollama/OpenAI-compatible mode with unallowlisted host: shows Endpoint, discovery, API key, and AFTERWORD_EMBEDDING_ALLOWED_HOSTS warning
    const remoteRaw = createPageData();
    remoteRaw.profile.embedding_backend = "openai-compatible";
    remoteRaw.profile.embedding_model = "BAAI/bge-m3";
    remoteRaw.profile.embedding_url = "http://host.docker.internal:8000/v1";
    remoteRaw.profile.embedding_api_key_set = true;
    const remoteData = await load({
      url: mockPage.url,
      data: remoteRaw as never,
    } as never);
    const remoteHtml = render(Page, {
      props: { data: remoteData as never, form: null },
    }).body;
    const remoteForm =
      remoteHtml.split('id="embedding-settings"')[1]?.split("</form>")[0] ?? "";
    expect(remoteForm).toContain('name="url"');
    expect(remoteForm).toContain('name="apiKey"');
    expect(remoteForm).toContain("Endpoint model discovery");
    expect(remoteForm).toContain("Discover models");
    expect(remoteForm).toContain("AFTERWORD_EMBEDDING_ALLOWED_HOSTS");
    expect(remoteForm).toContain("Already configured · leave blank to keep");
  });

  it("renders Sources triage controls, health-first ordering, Refresh all states, header sync tooltip, and OPML reactivation summary", async () => {
    mockPage.url = new URL("http://bookward.test/?view=sources");
    mockPage.shallow = null;

    const raw = createPageData();
    raw.sources = [
      {
        id: 10,
        name: "Paused Archive",
        label: "Paused Archive",
        url: "https://archive.example/rss.xml",
        enabled: 0,
        kind: "web",
        is_default: 0,
        is_custom: true,
        lifecycle: "permanent",
        filters: { include_genres: [], exclude_genres: [] },
        last_status: "error:Connection refused",
        last_scanned_at: null,
        last_attempted_at: null,
      },
      {
        id: 11,
        name: "Healthy Indie",
        label: "Healthy Indie",
        url: "https://indie.example/books.xml",
        enabled: 1,
        kind: "web",
        is_default: 0,
        is_custom: true,
        lifecycle: "permanent",
        filters: { include_genres: [], exclude_genres: [] },
        last_status: "ok:12",
        last_scanned_at: "2026-10-12T10:00:00Z",
        last_attempted_at: "2026-10-12T10:00:00Z",
      },
      {
        id: 12,
        name: "Empty Warning Feed",
        label: "Empty Warning Feed",
        url: "https://empty.example/atom.xml",
        enabled: 1,
        kind: "web",
        is_default: 0,
        is_custom: true,
        lifecycle: "permanent",
        filters: { include_genres: [], exclude_genres: [] },
        last_status: "empty:0",
        last_scanned_at: "2026-10-11T10:00:00Z",
        last_attempted_at: "2026-10-12T10:00:00Z",
      },
      {
        id: 13,
        name: "Broken Endpoint",
        label: "Broken Endpoint",
        url: "https://broken.example/feed.xml",
        enabled: 1,
        kind: "web",
        is_default: 0,
        is_custom: true,
        lifecycle: "permanent",
        filters: { include_genres: [], exclude_genres: [] },
        last_status: "error:Client error '404 Not Found'",
        last_scanned_at: "2026-10-09T10:00:00Z",
        last_attempted_at: "2026-10-12T10:00:00Z",
      },
    ] as never;

    const data = await load({
      url: mockPage.url,
      data: raw as never,
    } as never);
    const { body } = render(Page, {
      props: {
        data: data as never,
        form: null,
      },
    });

    expect(body).toContain('id="sources-search-input"');
    expect(body).toContain('aria-label="Filter sources by status"');
    expect(body).toContain(
      'title="Refresh all active feeds and recommendations"',
    );
    expect(body).toMatch(
      /action="\?\/runSync"[\s\S]*?aria-disabled="false"[\s\S]*?Refresh all/,
    );

    const errorIdx = body.indexOf("Broken Endpoint");
    const warningIdx = body.indexOf("Empty Warning Feed");
    const demoIdx = body.indexOf("Bookward demo books");
    const healthyIdx = body.indexOf("Healthy Indie");
    const pausedIdx = body.indexOf("Paused Archive");
    expect(errorIdx).toBeGreaterThan(-1);
    expect(errorIdx).toBeLessThan(warningIdx);
    expect(warningIdx).toBeLessThan(demoIdx);
    expect(demoIdx).toBeLessThan(healthyIdx);
    expect(healthyIdx).toBeLessThan(pausedIdx);

    // Sync pending: header tooltip and Sources Refresh all button reflect running sync
    const pendingRender = render(Page, {
      props: {
        data: data as never,
        form: {
          pending: true,
          message: "Refresh is still running.",
          job_id: "00000000-0000-4000-8000-000000000099",
        } as never,
      },
    });
    expect(pendingRender.body).toContain(
      'title="Refreshing active feeds and recommendations…"',
    );
    expect(pendingRender.body).toMatch(
      /action="\?\/runSync"[\s\S]*?aria-disabled="true"[\s\S]*?aria-busy="true"[\s\S]*?Refresh all/,
    );

    // Zero active sources: Refresh all button is natively disabled
    const zeroActiveRaw = createPageData();
    zeroActiveRaw.profile.default_source_enabled = 0;
    zeroActiveRaw.sources = [
      {
        id: 10,
        name: "Paused Archive",
        label: "Paused Archive",
        url: "https://archive.example/rss.xml",
        enabled: 0,
        kind: "web",
        is_default: 0,
        is_custom: true,
        lifecycle: "permanent",
        filters: { include_genres: [], exclude_genres: [] },
        last_status: null,
        last_scanned_at: null,
        last_attempted_at: null,
      },
    ] as never;
    const zeroActiveData = await load({
      url: mockPage.url,
      data: zeroActiveRaw as never,
    } as never);
    const zeroActiveRender = render(Page, {
      props: {
        data: zeroActiveData as never,
        form: null,
      },
    });
    expect(zeroActiveRender.body).toMatch(
      /action="\?\/runSync"[\s\S]*?<button[^>]*disabled[^>]*aria-disabled="true"[\s\S]*?Refresh all/,
    );

    // OPML reactivation summary in banner and StatusRegion
    const opmlReactivatedRender = render(Page, {
      props: {
        data: data as never,
        form: {
          message:
            "Added 1 permanent source and reactivated 2 paused permanent sources; background scan queued.",
          opmlImport: {
            imported: 1,
            reactivated: 2,
            duplicates: 1,
            skipped: 0,
            skipReasons: [],
          },
        } as never,
      },
    });
    expect(opmlReactivatedRender.body).toContain(
      "1 added · 2 reactivated · 1 duplicate · 0 skipped",
    );
  })

  it(
    "filters Sources client-side by search and status chips across lifecycle tabs with zero network requests and live StatusRegion announcements",
    async () => {
      mockPage.url = new URL("http://bookward.test/?view=sources");
      mockPage.shallow = null;

      const rawData = createPageData();
      rawData.sources = [
        {
          id: 21,
          name: "Healthy Sci-Fi",
          label: "Healthy Sci-Fi",
          url: "https://scifi.example/rss.xml",
          enabled: 1,
          kind: "web",
          is_default: 0,
          is_custom: true,
          lifecycle: "permanent",
          filters: { include_genres: [], exclude_genres: [] },
          last_status: "ok:15",
          last_scanned_at: "2026-10-12T10:00:00Z",
          last_attempted_at: "2026-10-12T10:00:00Z",
        },
        {
          id: 22,
          name: "Broken Magazine",
          label: "Broken Magazine",
          url: "https://broken-mag.example/feed.xml",
          enabled: 1,
          kind: "web",
          is_default: 0,
          is_custom: true,
          lifecycle: "permanent",
          filters: { include_genres: [], exclude_genres: [] },
          last_status: "error:Timeout",
          last_scanned_at: null,
          last_attempted_at: "2026-10-12T10:00:00Z",
        },
        {
          id: 23,
          name: "Paused Awards",
          label: "Paused Awards",
          url: "https://awards.example/atom.xml",
          enabled: 0,
          kind: "web",
          is_default: 0,
          is_custom: true,
          lifecycle: "permanent",
          filters: { include_genres: [], exclude_genres: [] },
          last_status: "ok:8",
          last_scanned_at: "2026-10-01T10:00:00Z",
          last_attempted_at: "2026-10-01T10:00:00Z",
        },
        {
          id: 24,
          name: "Seasonal Roundup",
          label: "Seasonal Roundup",
          url: "https://seasonal.example/2026.xml",
          enabled: 1,
          kind: "web",
          is_default: 0,
          is_custom: true,
          lifecycle: "one_time",
          filters: { include_genres: [], exclude_genres: [] },
          last_status: "filtered:0",
          last_scanned_at: null,
          last_attempted_at: "2026-10-12T10:00:00Z",
        },
        {
          id: 25,
          name: "Paused Summer List",
          label: "Paused Summer List",
          url: "pasted://25",
          enabled: 0,
          kind: "pasted",
          is_default: 0,
          is_custom: true,
          lifecycle: "permanent",
          filters: { include_genres: [], exclude_genres: [] },
          last_status: "ok:4",
          last_scanned_at: "2026-10-05T10:00:00Z",
          last_attempted_at: "2026-10-05T10:00:00Z",
        },
      ] as never;

      const domData = await load({
        url: mockPage.url,
        data: rawData as never,
      } as never);

      const bundle = await compileSvelteClientBundle({
        entryFile: "src/routes/__sources_triage_entry.ts",
        includeTailwindAndLayoutCss: false,
        files: {
          "src/routes/__sources_triage_entry.ts": `
            import { mount } from 'svelte';
            import Page from './+page.svelte';
            import { page } from '$app/state';

            window.__triageFetchCalls = [];
            window.fetch = async (input) => {
              const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
              window.__triageFetchCalls.push(url);
              return new Response('{}', {
                status: 202,
                headers: { 'content-type': 'application/json' },
              });
            };
            navigator.sendBeacon = () => true;

            const initialUrl = new URL('http://bookward.test/?view=sources');
            window.history.replaceState({}, '', initialUrl.toString());
            page.url = initialUrl;
            page.data = ${JSON.stringify(domData)};
            mount(Page, {
              target: document.getElementById('app'),
              props: { data: page.data, form: null },
            });
          `,
        },
      });

      const session = await CdpBrowserSession.launch({ width: 1024, height: 768 });
      try {
        await session.loadBundle(bundle);
        const result = await session.evaluate<{
          initialHeadings: string[];
          attentionHeadings: string[];
          attentionAnnouncement: string;
          urlSearchHeadings: string[];
          oneTimeAttentionHeadings: string[];
          oneTimeAnnouncement: string;
          pastedSearchByInternalUrlHeadings: string[];
          fetchCalls: string[];
        }>(`
          (async () => {
            await new Promise((r) => setTimeout(r, 30));
            const panelHeadings = () =>
              Array.from(document.querySelectorAll('#sources-active-panel h3')).map((h) =>
                (h.textContent ?? '').trim(),
              );
            const liveStatuses = () =>
              Array.from(document.querySelectorAll('[role="status"]'))
                .map((el) => (el.textContent ?? '').trim())
                .filter(Boolean)
                .join(' | ');
            const clickChip = (label) => {
              const btn = Array.from(
                document.querySelectorAll('[aria-label="Filter sources by status"] button'),
              ).find((b) => (b.textContent ?? '').includes(label));
              btn?.click();
            };

            const initialHeadings = panelHeadings();

            clickChip('Needs attention');
            await new Promise((r) => setTimeout(r, 40));
            const attentionHeadings = panelHeadings();
            const attentionAnnouncement = liveStatuses();

            clickChip('All');
            await new Promise((r) => setTimeout(r, 20));
            const searchInput = document.getElementById('sources-search-input');
            searchInput.value = 'AWARDS.EXAMPLE';
            searchInput.dispatchEvent(new Event('input', { bubbles: true }));
            await new Promise((r) => setTimeout(r, 220));
            const urlSearchHeadings = panelHeadings();

            const clearBtn = document.querySelector('[aria-label="Clear source search"]');
            clearBtn?.click();
            await new Promise((r) => setTimeout(r, 30));

            document.getElementById('sources-panel-tab-one_time')?.click();
            await new Promise((r) => setTimeout(r, 30));
            clickChip('Needs attention');
            await new Promise((r) => setTimeout(r, 40));
            const oneTimeAttentionHeadings = panelHeadings();
            const oneTimeAnnouncement = liveStatuses();

            clickChip('All');
            document.getElementById('sources-panel-tab-pasted')?.click();
            await new Promise((r) => setTimeout(r, 30));
            searchInput.value = 'pasted://';
            searchInput.dispatchEvent(new Event('input', { bubbles: true }));
            await new Promise((r) => setTimeout(r, 60));
            const pastedSearchByInternalUrlHeadings = panelHeadings();

            return {
              initialHeadings,
              attentionHeadings,
              attentionAnnouncement,
              urlSearchHeadings,
              oneTimeAttentionHeadings,
              oneTimeAnnouncement,
              pastedSearchByInternalUrlHeadings,
              fetchCalls: window.__triageFetchCalls,
            };
          })()
        `);

        expect(result.initialHeadings).toEqual([
          "Broken Magazine",
          "Bookward demo books",
          "Healthy Sci-Fi",
          "Paused Awards",
        ]);
        expect(result.attentionHeadings).toEqual(["Broken Magazine"]);
        expect(result.attentionAnnouncement).toContain(
          "1 of 4 permanent sources matches these filters.",
        );
        expect(result.urlSearchHeadings).toEqual(["Paused Awards"]);
        expect(result.oneTimeAttentionHeadings).toEqual(["Seasonal Roundup"]);
        expect(result.oneTimeAnnouncement).toContain(
          "1 of 1 one-time import matches these filters.",
        );
        expect(result.pastedSearchByInternalUrlHeadings).toEqual([]);
        expect(result.fetchCalls).toEqual([]);
      } finally {
        await session.close();
      }
    },
    30_000,
  )

  it("renders Backup & recovery warning, clear forms, and tolerated unreadable snapshot counts for nyt_api_key and association_librarything_api_key", async () => {
    mockPage.url = new URL("http://bookward.test/?view=settings");
    mockPage.shallow = null;

    const raw = createPageData();
    raw.profile.unreadable_secrets = [
      "nyt_api_key",
      "association_librarything_api_key",
    ];
    Object.assign(raw.backupStatus, {
      enabled: true,
      retention_count: 7,
      backups: [
        {
          id: "bookward-20261204T143000Z-aaaa1111",
          created_at: "2026-12-04T14:30:00+00:00",
          size_bytes: 628 * 1024,
          trigger: "scheduled",
          reads_count: 42,
          shortlist_count: 6,
          sources_count: 11,
          unreadable_secrets_count: 2,
        },
      ],
    });

    const data = await load({
      url: mockPage.url,
      data: raw as never,
    } as never);
    const { body } = render(Page, {
      props: {
        data: data as never,
        form: null,
      },
    });

    expect(body).toContain(
      "2 saved credentials cannot be decrypted with the current key",
    );
    expect(body).toContain(
      "Snapshots stay restorable by skipping known unreadable keys. Clear stale legacy credentials below to silence this warning.",
    );
    expect(body).toContain("New York Times Books API");
    expect(body).toContain("LibraryThing recommendations");
    expect(body).toContain('action="?/clearNytKey"');
    expect(body).toContain('action="?/clearLibraryThingKey"');
    expect(body).toContain(
      'aria-label="Clear saved key for New York Times Books API"',
    );
    expect(body).toContain(
      'aria-label="Clear saved key for LibraryThing recommendations"',
    );
    expect(body).toContain(
      "42 reads · 6 shortlisted · 11 sources · 2 unreadable keys tolerated",
    );
  });

  it(
    "clears unreadable NYT and LibraryThing keys in Settings via use:enhance with invalidateAll:false and preserves focus",
    async () => {
      mockPage.url = new URL("http://bookward.test/?view=settings");
      mockPage.shallow = null;
      const rawData = createPageData();
      rawData.profile.unreadable_secrets = [
        "nyt_api_key",
        "association_librarything_api_key",
      ];
      Object.assign(rawData.backupStatus, {
        enabled: true,
        retention_count: 7,
        backups: [],
      });
      const domData = await load({
        url: mockPage.url,
        data: rawData as never,
      } as never);

      const bundle = await compileSvelteClientBundle({
        entryFile: "src/routes/__clear_unreadable_keys_entry.ts",
        includeTailwindAndLayoutCss: false,
        files: {
          "src/routes/__clear_unreadable_keys_entry.ts": `
            import { mount } from 'svelte';
            import Page from './+page.svelte';
            import { page } from '$app/state';

            window.__recordedActions = [];
            window.__mockFormAction = async ({ action, formData }) => {
              const actionName = action.search;
              let recordedUpdateOpts = null;
              const isNyt = actionName === '?/clearNytKey';
              return {
                result: {
                  type: 'success',
                  status: 200,
                  data: isNyt
                    ? {
                        message: 'New York Times Books API key cleared.',
                        reloadWorkspace: false,
                        delta: { profile: { nyt_api_key_set: false } },
                      }
                    : {
                        message: 'LibraryThing API key cleared and recommendations provider disabled.',
                        reloadWorkspace: false,
                        delta: {
                          profile: {
                            associations: {
                              openlibrary_enabled: false,
                              openlibrary_contact: '',
                              librarything_enabled: false,
                              librarything_api_key_set: false,
                              google_books_api_key_set: false,
                            },
                          },
                        },
                      },
                },
                apply: async (opts) => {
                  recordedUpdateOpts = opts;
                  window.__recordedActions.push({
                    action: actionName,
                    profileId: formData.get('__profile_id'),
                    view: formData.get('view'),
                    invalidateAll: opts?.invalidateAll,
                  });
                },
              };
            };

            window.fetch = async () =>
              new Response('{}', {
                status: 200,
                headers: { 'content-type': 'application/json' },
              });
            navigator.sendBeacon = () => true;

            const initialUrl = new URL('http://bookward.test/?view=settings');
            window.history.replaceState({}, '', initialUrl.toString());
            page.url = initialUrl;
            page.data = ${JSON.stringify(domData)};
            mount(Page, {
              target: document.getElementById('app'),
              props: { data: page.data, form: null },
            });
          `,
        },
      });

      const session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
      try {
        await session.loadBundle(bundle);
        const result = await session.evaluate<{
          initialHeading: string;
          afterNytHeading: string;
          activeAfterNytLabel: string;
          warningPresentAfterBoth: boolean;
          activeInsideBackupRecoveryAfterBoth: boolean;
          recordedActions: Array<{
            action: string;
            profileId: string | null;
            view: string | null;
            invalidateAll: boolean | undefined;
          }>;
        }>(`
          (async () => {
            await new Promise((r) => setTimeout(r, 30));
            Array.from(document.querySelectorAll('button')).find((b) => b.textContent.trim() === 'Open Backup').click();
            await new Promise((r) => setTimeout(r, 30));
            const warning = () => document.querySelector('[data-unreadable-credentials-warning]');
            const initialHeading = (warning()?.querySelector('h3')?.textContent ?? '').trim();

            const nytBtn = document.querySelector('button[aria-label="Clear saved key for New York Times Books API"]');
            nytBtn?.focus();
            nytBtn?.click();
            await new Promise((r) => setTimeout(r, 40));

            const afterNytHeading = (warning()?.querySelector('h3')?.textContent ?? '').trim();
            const activeAfterNytLabel = document.activeElement?.getAttribute('aria-label') ?? '';

            const ltBtn = document.querySelector('button[aria-label="Clear saved key for LibraryThing recommendations"]');
            ltBtn?.click();
            await new Promise((r) => setTimeout(r, 40));

            const warningPresentAfterBoth = Boolean(warning());
            const activeInsideBackupRecoveryAfterBoth = Boolean(
              document.activeElement?.closest('#backup-recovery'),
            );

            return {
              initialHeading,
              afterNytHeading,
              activeAfterNytLabel,
              warningPresentAfterBoth,
              activeInsideBackupRecoveryAfterBoth,
              recordedActions: window.__recordedActions,
            };
          })()
        `);

        expect(result.initialHeading).toBe(
          "2 saved credentials cannot be decrypted with the current key",
        );
        expect(result.afterNytHeading).toBe(
          "1 saved credential cannot be decrypted with the current key",
        );
        expect(result.activeAfterNytLabel).toBe(
          "Clear saved key for LibraryThing recommendations",
        );
        expect(result.warningPresentAfterBoth).toBe(false);
        expect(result.activeInsideBackupRecoveryAfterBoth).toBe(true);
        expect(result.recordedActions).toEqual([
          {
            action: "?/clearNytKey",
            profileId: "profile-1",
            view: "settings",
            invalidateAll: false,
          },
          {
            action: "?/clearLibraryThingKey",
            profileId: "profile-1",
            view: "settings",
            invalidateAll: false,
          },
        ]);
      } finally {
        await session.close();
      }
    },
    30_000,
  );

  it("discloses digest payload fields and webhook HTTPS/auth requirements in settings", async () => {
    const { readFileSync } = await import("node:fs");
    const { resolve } = await import("node:path");
    const settingsSource = readFileSync(
      resolve(process.cwd(), "src/lib/components/reader/SettingsView.svelte"),
      "utf8",
    );
    expect(settingsSource).toContain(
      "book titles, authors, scores, recommendation reasons, and source names",
    );
    expect(settingsSource).toContain("HTTPS is required for all webhook URLs");
    expect(settingsSource).toContain("authorization header or a signing secret");
  });

  it("SSR-hydrates ?source=<active_id> without unfiltered flashes and renders inline empty-state and paused/missing source recovery UI", async () => {
    const activeSources = [
      {
        id: 14,
        label: "Tor.com Sci-Fi",
        url: "https://example.org/tor.xml",
        kind: "web",
        lifecycle: "permanent",
        enabled: 1,
        is_custom: 1,
        last_scanned_at: "2026-06-01T10:00:00Z",
        last_status: "ok",
        filters: { include_genres: [], exclude_genres: [] },
      },
      {
        id: 19,
        label: "Paused Speculative Feed",
        url: "https://example.org/paused.xml",
        kind: "web",
        lifecycle: "permanent",
        enabled: 0,
        is_custom: 1,
        last_scanned_at: "2026-06-01T10:00:00Z",
        last_status: "ok",
        filters: { include_genres: [], exclude_genres: [] },
      },
    ];

    // 1. Active source with books
    mockPage.url = new URL("http://bookward.test/?source=14");
    mockPage.shallow = null;
    const activeData = await load({
      url: mockPage.url,
      data: {
        ...createPageData(),
        recommendation_run_id: "",
        books: [],
        hydrated: { discover: true, saved: false, decisions: false, history: false },
        sources: activeSources,
        discover_source_slice: {
          source_id: 14,
          items: [
            {
              id: 501,
              recommendation_run_id: "run-src-14",
              title: "Orbital Echo",
              author: "A. Author",
              cover_url: "",
              source_url: "https://example.org/orbital-echo",
              source_id: 14,
              source_name: "Tor.com Sci-Fi",
              source_enabled: true,
              quality_status: "accepted",
              published_on: "2025-02-01",
              published_kind: "publication",
              genres: ["Space Opera"],
              series_label: null,
              score: 91,
              metadata_confidence: 0.9,
              synopsis: "Sci-fi pick from Tor.com.",
              explanation: ["Matches your sci-fi reads"],
              reason: "Matches your sci-fi reads",
              status: "recommended",
            },
          ],
          has_more: false,
          recommendation_run_id: "run-src-14",
        },
        discover_source_notice: null,
      } as never,
    } as never);
    const activeSsr = render(Page, {
      props: { data: activeData as never, form: null },
    });
    expect(activeSsr.body).toContain("Orbital Echo");
    expect(activeSsr.body).toContain("Tor.com Sci-Fi");
    expect(activeSsr.body).toContain("Clear source");
    expect(activeSsr.body).not.toContain("Searching recommendations");
    expect(activeSsr.body).not.toContain("No books match these filters");

    // 2. Active source with empty slice shows inline Clear filters CTA
    const emptySliceData = await load({
      url: mockPage.url,
      data: {
        ...createPageData(),
        recommendation_run_id: "",
        books: [],
        hydrated: { discover: true, saved: false, decisions: false, history: false },
        sources: activeSources,
        discover_source_slice: {
          source_id: 14,
          items: [],
          has_more: false,
          recommendation_run_id: "",
        },
        discover_source_notice: null,
      } as never,
    } as never);
    const emptySsr = render(Page, {
      props: { data: emptySliceData as never, form: null },
    });
    expect(emptySsr.body).toContain("No books match these filters");
    expect(emptySsr.body).toContain("data-clear-filters");
    expect(emptySsr.body).toContain("Clear filters");

    // 3. Paused source renders warning InlineAlert with Manage sources + dismiss
    mockPage.url = new URL("http://bookward.test/?source=19");
    const pausedData = await load({
      url: mockPage.url,
      data: {
        ...createPageData(),
        recommendation_run_id: "",
        books: [],
        hydrated: { discover: true, saved: false, decisions: false, history: false },
        sources: activeSources,
        discover_source_slice: null,
        discover_source_notice: {
          reason: "paused",
          source_id: 19,
          label: "Paused Speculative Feed",
        },
      } as never,
    } as never);
    const pausedSsr = render(Page, {
      props: { data: pausedData as never, form: null },
    });
    expect(pausedSsr.body).toContain('role="alert"');
    expect(pausedSsr.body).toContain("Paused Speculative Feed");
    expect(pausedSsr.body).toContain("Manage sources");
    expect(pausedSsr.body).toContain("data-source-notice-dismiss");

    // 4. Missing source renders warning InlineAlert without Manage sources
    mockPage.url = new URL("http://bookward.test/?source=999");
    const missingData = await load({
      url: mockPage.url,
      data: {
        ...createPageData(),
        recommendation_run_id: "",
        books: [],
        hydrated: { discover: true, saved: false, decisions: false, history: false },
        sources: activeSources,
        discover_source_slice: null,
        discover_source_notice: {
          reason: "missing",
          source_id: 999,
          label: null,
        },
      } as never,
    } as never);
    const missingSsr = render(Page, {
      props: { data: missingData as never, form: null },
    });
    expect(missingSsr.body).toContain('role="alert"');
    expect(missingSsr.body).toContain("That source is no longer available");
    expect(missingSsr.body).not.toContain("data-source-notice-manage");
  });

  it(
    "gates wrong-source cards immediately on source switch with 0ms fetch, recovers filtered empty states in one click, and normalizes paused ?source= links",
    async () => {
      const sources = [
        {
          id: 14,
          label: "Tor.com Sci-Fi",
          url: "https://example.org/tor.xml",
          kind: "web",
          lifecycle: "permanent",
          enabled: 1,
          is_custom: 1,
          last_scanned_at: "2026-06-01T10:00:00Z",
          last_status: "ok",
          filters: { include_genres: [], exclude_genres: [] },
        },
        {
          id: 22,
          label: "London Review of Books",
          url: "https://example.org/lrb.xml",
          kind: "web",
          lifecycle: "permanent",
          enabled: 1,
          is_custom: 1,
          last_scanned_at: "2026-06-01T10:00:00Z",
          last_status: "ok",
          filters: { include_genres: [], exclude_genres: [] },
        },
        {
          id: 19,
          label: "Paused Speculative Feed",
          url: "https://example.org/paused.xml",
          kind: "web",
          lifecycle: "permanent",
          enabled: 0,
          is_custom: 1,
          last_scanned_at: "2026-06-01T10:00:00Z",
          last_status: "ok",
          filters: { include_genres: [], exclude_genres: [] },
        },
      ];
      const makeBook = (id: number, title: string, sourceId: number, sourceName: string) => ({
        id,
        recommendation_run_id: `run-${sourceId}`,
        title,
        author: "A. Author",
        cover_url: "",
        source_url: `https://example.org/book-${id}`,
        source_id: sourceId,
        source_name: sourceName,
        source_enabled: true,
        quality_status: "accepted",
        published_on: "2025-02-01",
        published_kind: "publication",
        genres: ["Space Opera"],
        series_label: null,
        score: 90,
        metadata_confidence: 0.9,
        synopsis: "Synopsis",
        explanation: ["Reason"],
        reason: "Reason",
        status: "recommended",
      });

      const activeMountUrl = new URL("http://bookward.test/?source=14");
      mockPage.url = activeMountUrl;
      mockPage.shallow = null;
      const domData = await load({
        url: activeMountUrl,
        data: {
          ...createPageData(),
          recommendation_run_id: "",
          books: [],
          hydrated: { discover: true, saved: false, decisions: false, history: false },
          sources,
          discover_source_slice: {
            source_id: 14,
            items: [makeBook(501, "Tor Source Book", 14, "Tor.com Sci-Fi")],
            has_more: false,
            recommendation_run_id: "run-14",
          },
          discover_source_notice: null,
        } as never,
      } as never);

      const lrbBook = makeBook(602, "LRB Essay Collection", 22, "London Review of Books");
      const allSourcesBook = makeBook(703, "All Sources Orbital Hit", 14, "Tor.com Sci-Fi");

      const bundle = await compileSvelteClientBundle({
        entryFile: "src/routes/__discover_source_hydration_entry.ts",
        includeTailwindAndLayoutCss: false,
        files: {
          "src/routes/__discover_source_hydration_entry.ts": `
            import { mount } from 'svelte';
            import Page from './+page.svelte';
            import { page } from '$app/state';

            window.__recommendationFetches = [];
            const lrbBook = ${JSON.stringify(lrbBook)};
            const allSourcesBook = ${JSON.stringify(allSourcesBook)};

            window.fetch = async (input) => {
              const url = new URL(typeof input === 'string' ? input : input.toString(), window.location.origin);
              if (url.pathname === '/api/recommendations') {
                const sourceId = url.searchParams.get('source_id');
                const search = url.searchParams.get('search') || '';
                window.__recommendationFetches.push({
                  sourceId,
                  search,
                  ts: performance.now(),
                });
                if (sourceId === '22' && !search) {
                  await new Promise((resolve) => setTimeout(resolve, 120));
                  return new Response(
                    JSON.stringify({ items: [lrbBook], has_more: false, recommendation_run_id: 'run-22' }),
                    { status: 200, headers: { 'content-type': 'application/json' } },
                  );
                }
                if (sourceId === '22' && search === 'orbital') {
                  return new Response(
                    JSON.stringify({ items: [], has_more: false, recommendation_run_id: '' }),
                    { status: 200, headers: { 'content-type': 'application/json' } },
                  );
                }
                if (!sourceId && search === 'orbital') {
                  return new Response(
                    JSON.stringify({ items: [allSourcesBook], has_more: false, recommendation_run_id: 'run-all-search' }),
                    { status: 200, headers: { 'content-type': 'application/json' } },
                  );
                }
                return new Response(
                  JSON.stringify({ items: [allSourcesBook], has_more: false, recommendation_run_id: 'run-unfiltered' }),
                  { status: 200, headers: { 'content-type': 'application/json' } },
                );
              }
              return new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } });
            };
            navigator.sendBeacon = () => true;

            const initialUrl = new URL('http://bookward.test/?source=14');
            window.history.replaceState({}, '', initialUrl.toString());
            page.url = initialUrl;
            page.data = ${JSON.stringify(domData)};
            mount(Page, {
              target: document.getElementById('app'),
              props: { data: page.data, form: null },
            });
          `,
        },
      });

      const session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
      try {
        await session.loadBundle(bundle);
        const result = await session.evaluate<{
          initialBookVisible: boolean;
          fetchesOnMount: number;
          midSwitchOldBookVisible: boolean;
          midSwitchLoadingVisible: boolean;
          midSwitchFetchFiredImmediately: boolean;
          afterSwitchNewBookVisible: boolean;
          emptyHasClearFilters: boolean;
          emptyHasShowAllSources: boolean;
          afterShowAllSourcesBookVisible: boolean;
          afterShowAllSourcesSearchValue: string;
        }>(`
          (async () => {
            await new Promise((r) => setTimeout(r, 40));
            const initialBookVisible = document.body.textContent.includes('Tor Source Book');
            const fetchesOnMount = window.__recommendationFetches.length;

            // Switch Source dropdown from 14 -> 22
            const sourceSelect = Array.from(document.querySelectorAll('select')).find((el) =>
              Array.from(el.options).some((opt) => opt.textContent?.includes('London Review of Books')),
            );
            sourceSelect.value = '22';
            sourceSelect.dispatchEvent(new Event('change', { bubbles: true }));

            // Check within 30ms (well under 180ms debounce): old card must be gone, loading shown, fetch already fired
            await new Promise((r) => setTimeout(r, 30));
            const midSwitchOldBookVisible = document.body.textContent.includes('Tor Source Book');
            const midSwitchLoadingVisible = document.body.textContent.includes('Searching recommendations');
            const midSwitchFetchFiredImmediately = window.__recommendationFetches.some(
              (entry) => entry.sourceId === '22',
            );

            // Wait for 120ms delayed response to settle
            await new Promise((r) => setTimeout(r, 150));
            const afterSwitchNewBookVisible = document.body.textContent.includes('LRB Essay Collection');

            // Type search 'orbital' while source 22 is active -> empty state with Clear filters + Show all sources
            const searchInput = document.querySelector('input[aria-label="Search recommendations"]');
            searchInput.value = 'orbital';
            searchInput.dispatchEvent(new Event('input', { bubbles: true }));
            await new Promise((r) => setTimeout(r, 260));

            const emptyHasClearFilters = Boolean(document.querySelector('[data-clear-filters]'));
            const emptyHasShowAllSources = Boolean(document.querySelector('[data-show-all-sources]'));

            // Click Show all sources -> keeps search 'orbital' and loads matching book across all sources
            document.querySelector('[data-show-all-sources]')?.click();
            await new Promise((r) => setTimeout(r, 80));

            const afterShowAllSourcesBookVisible = document.body.textContent.includes('All Sources Orbital Hit');
            const afterShowAllSourcesSearchValue = searchInput.value;

            return {
              initialBookVisible,
              fetchesOnMount,
              midSwitchOldBookVisible,
              midSwitchLoadingVisible,
              midSwitchFetchFiredImmediately,
              afterSwitchNewBookVisible,
              emptyHasClearFilters,
              emptyHasShowAllSources,
              afterShowAllSourcesBookVisible,
              afterShowAllSourcesSearchValue,
            };
          })()
        `);

        expect(result.initialBookVisible).toBe(true);
        expect(result.fetchesOnMount).toBe(0);
        expect(result.midSwitchOldBookVisible).toBe(false);
        expect(result.midSwitchLoadingVisible).toBe(true);
        expect(result.midSwitchFetchFiredImmediately).toBe(true);
        expect(result.afterSwitchNewBookVisible).toBe(true);
        expect(result.emptyHasClearFilters).toBe(true);
        expect(result.emptyHasShowAllSources).toBe(true);
        expect(result.afterShowAllSourcesBookVisible).toBe(true);
        expect(result.afterShowAllSourcesSearchValue).toBe("orbital");
      } finally {
        await session.close();
      }
    },
    30_000,
  );

  it(
    "starts an unfiltered Discover run when clearing a source filter after a failed SSR source slice fetch",
    async () => {
      const sources = [
        {
          id: 14,
          label: "Tor.com Sci-Fi",
          url: "https://example.org/tor.xml",
          kind: "web",
          lifecycle: "permanent",
          enabled: 1,
          is_custom: 1,
          last_scanned_at: "2026-06-01T10:00:00Z",
          last_status: "ok",
          filters: { include_genres: [], exclude_genres: [] },
        },
      ];
      const unfilteredBook = {
        id: 801,
        recommendation_run_id: "run-unfiltered-recovered",
        title: "Recovered Unfiltered Novel",
        author: "B. Author",
        cover_url: "",
        source_url: "https://example.org/book-801",
        source_id: 14,
        source_name: "Tor.com Sci-Fi",
        source_enabled: true,
        quality_status: "accepted",
        published_on: "2025-03-01",
        published_kind: "publication",
        genres: ["Space Opera"],
        series_label: null,
        score: 92,
        metadata_confidence: 0.9,
        synopsis: "Unfiltered recovery pick.",
        explanation: ["Matches your reading history"],
        reason: "Matches your reading history",
        status: "recommended",
      };

      const mountUrl = new URL("http://bookward.test/?source=14");
      mockPage.url = mountUrl;
      mockPage.shallow = null;
      const domData = await load({
        url: mountUrl,
        data: {
          ...createPageData(),
          recommendation_run_id: "",
          books: [],
          recommendations_has_more: false,
          recommendedCandidateCount: 0,
          hydrated: { discover: true, saved: false, decisions: false, history: false },
          sources,
          discover_source_slice: null,
          discover_source_notice: null,
        } as never,
      } as never);

      const bundle = await compileSvelteClientBundle({
        entryFile: "src/routes/__discover_source_failed_ssr_entry.ts",
        includeTailwindAndLayoutCss: false,
        files: {
          "src/routes/__discover_source_failed_ssr_entry.ts": `
            import { mount } from 'svelte';
            import Page from './+page.svelte';
            import { page } from '$app/state';

            window.__recommendationFetches = [];
            const unfilteredBook = ${JSON.stringify(unfilteredBook)};

            window.fetch = async (input) => {
              const url = new URL(typeof input === 'string' ? input : input.toString(), window.location.origin);
              if (url.pathname === '/api/recommendations') {
                const sourceId = url.searchParams.get('source_id');
                window.__recommendationFetches.push({
                  sourceId,
                  search: url.searchParams.get('search') || '',
                  offset: url.searchParams.get('offset') || '0',
                });
                if (sourceId === '14') {
                  return new Response(
                    JSON.stringify({ detail: 'Source slice temporarily unavailable' }),
                    { status: 503, headers: { 'content-type': 'application/json' } },
                  );
                }
                return new Response(
                  JSON.stringify({
                    items: [unfilteredBook],
                    has_more: false,
                    recommendation_run_id: 'run-unfiltered-recovered',
                  }),
                  { status: 200, headers: { 'content-type': 'application/json' } },
                );
              }
              return new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } });
            };
            navigator.sendBeacon = () => true;

            const initialUrl = new URL('http://bookward.test/?source=14');
            window.history.replaceState({}, '', initialUrl.toString());
            page.url = initialUrl;
            page.data = ${JSON.stringify(domData)};
            mount(Page, {
              target: document.getElementById('app'),
              props: { data: page.data, form: null },
            });
          `,
        },
      });

      const session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
      try {
        await session.loadBundle(bundle);
        const result = await session.evaluate<{
          hadUnfilteredBeforeClear: boolean;
          sawSourceError: boolean;
          sawRecoveredBook: boolean;
          sawCaughtUpEmpty: boolean;
          unfilteredFetchesAfterClear: number;
        }>(`
          (async () => {
            const deadline = Date.now() + 4000;
            while (
              Date.now() < deadline &&
              !(document.body.textContent || '').includes('Source slice temporarily unavailable')
            ) {
              await new Promise((r) => setTimeout(r, 20));
            }
            const sawSourceError = (document.body.textContent || '').includes(
              'Source slice temporarily unavailable',
            );
            const hadUnfilteredBeforeClear = window.__recommendationFetches.some(
              (entry) => !entry.sourceId,
            );

            // Clear the source filter via the source selector (reset to All sources)
            const sourceSelect = Array.from(document.querySelectorAll('select')).find((el) =>
              Array.from(el.options).some((opt) => opt.textContent?.includes('Tor.com Sci-Fi')),
            );
            sourceSelect.value = '';
            sourceSelect.dispatchEvent(new Event('change', { bubbles: true }));

            const recoveryDeadline = Date.now() + 4000;
            while (
              Date.now() < recoveryDeadline &&
              !(document.body.textContent || '').includes('Recovered Unfiltered Novel')
            ) {
              await new Promise((r) => setTimeout(r, 20));
            }

            const textAfterClear = document.body.textContent || '';
            return {
              hadUnfilteredBeforeClear,
              sawSourceError,
              sawRecoveredBook: textAfterClear.includes('Recovered Unfiltered Novel'),
              sawCaughtUpEmpty: textAfterClear.includes('You are all caught up'),
              unfilteredFetchesAfterClear: window.__recommendationFetches.filter(
                (entry) => !entry.sourceId,
              ).length,
            };
          })()
        `);

        expect(result.sawSourceError).toBe(true);
        expect(result.hadUnfilteredBeforeClear).toBe(false);
        expect(result.unfilteredFetchesAfterClear).toBe(1);
        expect(result.sawRecoveredBook).toBe(true);
        expect(result.sawCaughtUpEmpty).toBe(false);
      } finally {
        await session.close();
      }
    },
    30_000,
  );

  it("renders exclude-only, empty-exclude, and combined source/similar + exclude_genre Discover SSR slices without loading spinners", async () => {
    const activeSources = [
      {
        id: 14,
        label: "Tor.com Sci-Fi",
        name: "Tor.com Sci-Fi",
        url: "https://example.org/tor.xml",
        kind: "web",
        lifecycle: "permanent",
        enabled: 1,
        is_default: 0,
        is_custom: true,
        filters: { include_genres: [], exclude_genres: [] },
      },
    ];
    const sciFiBook = {
      id: 801,
      recommendation_run_id: "run-excl-1",
      title: "Hyperion Cantos",
      author: "Dan Simmons",
      cover_url: "",
      source_url: "https://example.org/hyperion",
      source_id: 14,
      source_name: "Tor.com Sci-Fi",
      source_enabled: true,
      quality_status: "accepted",
      published_on: "2025-02-01",
      published_kind: "publication",
      genres: ["Science Fiction"],
      series_label: null,
      score: 94,
      metadata_confidence: 0.9,
      synopsis: "A sci-fi pilgrimage.",
      explanation: ["Matches your sci-fi reads"],
      reason: "Matches your sci-fi reads",
      status: "recommended",
    };

    // 1. Exclude-only with matching books
    mockPage.url = new URL("http://bookward.test/?exclude_genre=Romance");
    mockPage.shallow = null;
    const excludeData = await load({
      url: mockPage.url,
      data: {
        ...createPageData(),
        recommendation_run_id: "",
        books: [],
        recommendation_genres: ["Romance", "Science Fiction"],
        hydrated: { discover: true, saved: false, decisions: false, history: false },
        sources: activeSources,
        discover_exclude_slice: {
          exclude_genres: ["Romance"],
          items: [sciFiBook],
          has_more: false,
          recommendation_run_id: "run-excl-1",
        },
      } as never,
    } as never);
    const excludeSsr = render(Page, {
      props: { data: excludeData as never, form: null },
    });
    expect(excludeSsr.body).toContain("Hyperion Cantos");
    expect(excludeSsr.body).not.toContain("Searching recommendations");
    expect(excludeSsr.body).not.toContain("No books match these filters");

    // 2. Exclude-only with empty result renders empty filter state, not spinner
    const emptyExcludeData = await load({
      url: mockPage.url,
      data: {
        ...createPageData(),
        recommendation_run_id: "",
        books: [],
        recommendation_genres: ["Romance"],
        hydrated: { discover: true, saved: false, decisions: false, history: false },
        sources: activeSources,
        discover_exclude_slice: {
          exclude_genres: ["Romance"],
          items: [],
          has_more: false,
          recommendation_run_id: "",
        },
      } as never,
    } as never);
    const emptyExcludeSsr = render(Page, {
      props: { data: emptyExcludeData as never, form: null },
    });
    expect(emptyExcludeSsr.body).toContain("No books match these filters");
    expect(emptyExcludeSsr.body).toContain("Clear filters");
    expect(emptyExcludeSsr.body).not.toContain("Searching recommendations");

    // 3. Combined source + exclude_genre
    mockPage.url = new URL("http://bookward.test/?source=14&exclude_genre=Romance");
    const sourceExcludeData = await load({
      url: mockPage.url,
      data: {
        ...createPageData(),
        recommendation_run_id: "",
        books: [],
        recommendation_genres: ["Romance", "Science Fiction"],
        hydrated: { discover: true, saved: false, decisions: false, history: false },
        sources: activeSources,
        discover_source_slice: {
          source_id: 14,
          exclude_genres: ["Romance"],
          items: [sciFiBook],
          has_more: false,
          recommendation_run_id: "run-src-excl-1",
        },
      } as never,
    } as never);
    const sourceExcludeSsr = render(Page, {
      props: { data: sourceExcludeData as never, form: null },
    });
    expect(sourceExcludeSsr.body).toContain("Hyperion Cantos");
    expect(sourceExcludeSsr.body).not.toContain("Searching recommendations");

    // 4. Combined similar_to_read + exclude_genre
    mockPage.url = new URL(
      "http://bookward.test/?similar_to_read=10&exclude_genre=Romance",
    );
    const similarExcludeData = await load({
      url: mockPage.url,
      data: {
        ...createPageData(),
        recommendation_run_id: "",
        books: [],
        recommendation_genres: ["Romance", "Science Fiction"],
        hydrated: { discover: true, saved: false, decisions: false, history: false },
        sources: activeSources,
        discover_similar_slice: {
          similar_to_read: 10,
          similar_to_candidate: null,
          source_id: null,
          exclude_genres: ["Romance"],
          items: [sciFiBook],
          has_more: false,
          similar_anchor: {
            entity_type: "read",
            entity_id: 10,
            title: "Dune",
            author: "Frank Herbert",
            cache_status: "cached",
          },
        },
      } as never,
    } as never);
    const similarExcludeSsr = render(Page, {
      props: { data: similarExcludeData as never, form: null },
    });
    expect(similarExcludeSsr.body).toContain("Hyperion Cantos");
    expect(similarExcludeSsr.body).not.toContain("Searching recommendations");
  });

  it(
    "hydrates exclude-only and combined SSR slices with zero mount-time re-fetch and loads unfiltered Discover when clearing the last exclusion",
    async () => {
      const activeSources = [
        {
          id: 14,
          label: "Tor.com Sci-Fi",
          name: "Tor.com Sci-Fi",
          url: "https://example.org/tor.xml",
          kind: "web",
          lifecycle: "permanent",
          enabled: 1,
          is_default: 0,
          is_custom: true,
          filters: { include_genres: [], exclude_genres: [] },
        },
      ];
      const sciFiBook = {
        id: 801,
        recommendation_run_id: "run-excl-1",
        title: "Hyperion Cantos",
        author: "Dan Simmons",
        cover_url: "",
        source_url: "https://example.org/hyperion",
        source_id: 14,
        source_name: "Tor.com Sci-Fi",
        source_enabled: true,
        quality_status: "accepted",
        published_on: "2025-02-01",
        published_kind: "publication",
        genres: ["Science Fiction"],
        series_label: null,
        score: 94,
        metadata_confidence: 0.9,
        synopsis: "A sci-fi pilgrimage.",
        explanation: ["Matches your sci-fi reads"],
        reason: "Matches your sci-fi reads",
        status: "recommended",
      };
      const unfilteredBook = {
        ...sciFiBook,
        id: 802,
        recommendation_run_id: "run-unfiltered-1",
        title: "Unfiltered Romance Novel",
        author: "J. Austen",
        genres: ["Romance"],
      };
      const domData = {
        ...createPageData(),
        recommendation_run_id: "",
        books: [],
        recommendations_has_more: false,
        recommendation_genres: ["Romance", "Science Fiction"],
        hydrated: { discover: true, saved: false, decisions: false, history: false },
        recommendedCandidateCount: 2,
        sources: activeSources,
        discover_exclude_slice: {
          exclude_genres: ["Romance"],
          items: [sciFiBook],
          has_more: false,
          recommendation_run_id: "run-excl-1",
        },
        discover_source_slice: null,
        discover_similar_slice: null,
        discover_source_notice: null,
        initialSourcesView: null,
        initialSettingsView: null,
      };

      const bundle = await compileSvelteClientBundle({
        entryFile: "src/routes/__discover_exclude_ssr_entry.ts",
        includeTailwindAndLayoutCss: false,
        files: {
          "src/routes/__discover_exclude_ssr_entry.ts": `
            import { mount } from 'svelte';
            import Page from './+page.svelte';
            import { page } from '$app/state';

            const unfilteredBook = ${JSON.stringify(unfilteredBook)};
            window.__recommendationFetches = [];
            window.fetch = async (input) => {
              const url = new URL(typeof input === 'string' ? input : input.toString(), window.location.origin);
              if (url.pathname === '/api/recommendations') {
                window.__recommendationFetches.push({
                  search: url.search,
                  excludeGenres: url.searchParams.getAll('exclude_genre'),
                  sourceId: url.searchParams.get('source_id'),
                });
                return new Response(
                  JSON.stringify({
                    items: [unfilteredBook],
                    has_more: false,
                    recommendation_run_id: 'run-unfiltered-1',
                  }),
                  { status: 200, headers: { 'content-type': 'application/json' } },
                );
              }
              return new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } });
            };
            navigator.sendBeacon = () => true;

            const initialUrl = new URL('http://bookward.test/?exclude_genre=Romance');
            window.history.replaceState({}, '', initialUrl.toString());
            page.url = initialUrl;
            page.data = ${JSON.stringify(domData)};
            mount(Page, {
              target: document.getElementById('app'),
              props: { data: page.data, form: null },
            });
          `,
        },
      });

      const session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
      try {
        await session.loadBundle(bundle);
        const result = await session.evaluate<{
          initialHasFilteredBook: boolean;
          fetchesOnMount: number;
          unfilteredLoadedAfterClear: boolean;
          fetchesAfterClear: Array<{
            search: string;
            excludeGenres: string[];
            sourceId: string | null;
          }>;
        }>(`
          (async () => {
            await new Promise((r) => setTimeout(r, 300));
            const initialHasFilteredBook = (document.body.textContent || '').includes(
              'Hyperion Cantos',
            );
            const fetchesOnMount = window.__recommendationFetches.length;

            // Click the Romance exclusion chip to remove the last filter
            const removeBtn = Array.from(document.querySelectorAll('button')).find((btn) =>
              (btn.textContent || '').includes('Romance') &&
              (btn.getAttribute('aria-label') || btn.textContent || '').toLowerCase().includes('romance'),
            );
            if (removeBtn) {
              removeBtn.click();
            }

            const deadline = Date.now() + 4000;
            while (
              Date.now() < deadline &&
              !(document.body.textContent || '').includes('Unfiltered Romance Novel')
            ) {
              await new Promise((r) => setTimeout(r, 25));
            }

            return {
              initialHasFilteredBook,
              fetchesOnMount,
              unfilteredLoadedAfterClear: (document.body.textContent || '').includes(
                'Unfiltered Romance Novel',
              ),
              fetchesAfterClear: window.__recommendationFetches,
            };
          })()
        `);

        expect(result.initialHasFilteredBook).toBe(true);
        expect(result.fetchesOnMount).toBe(0);
        expect(result.unfilteredLoadedAfterClear).toBe(true);
        expect(result.fetchesAfterClear).toHaveLength(1);
        expect(result.fetchesAfterClear[0]?.excludeGenres).toEqual([]);
      } finally {
        await session.close();
      }
    },
    30_000,
  );

  it(
    "hydrates length, publication year, series, and combined SSR slices with zero mount-time re-fetch and preserves length when clearing an invalid source",
    async () => {
      const activeSources = [
        {
          id: 14,
          label: "Tor.com Sci-Fi",
          name: "Tor.com Sci-Fi",
          url: "https://example.org/tor.xml",
          kind: "web",
          lifecycle: "permanent",
          enabled: 1,
          is_default: 0,
          is_custom: true,
          filters: { include_genres: [], exclude_genres: [] },
        },
        {
          id: 19,
          label: "Paused Speculative Feed",
          name: "Paused Speculative Feed",
          url: "https://example.org/paused.xml",
          kind: "web",
          lifecycle: "permanent",
          enabled: 0,
          is_default: 0,
          is_custom: true,
          filters: { include_genres: [], exclude_genres: [] },
        },
      ];
      const filteredBook = {
        id: 811,
        recommendation_run_id: "run-filtered-1",
        title: "Compact Starfield",
        author: "A. Novelist",
        cover_url: "",
        source_url: "https://example.org/compact-starfield",
        source_id: 14,
        source_name: "Tor.com Sci-Fi",
        source_enabled: true,
        quality_status: "accepted",
        published_on: "2023-05-01",
        published_kind: "publication",
        genres: ["Science Fiction"],
        series_label: null,
        score: 95,
        metadata_confidence: 0.9,
        synopsis: "Short standalone sci-fi.",
        explanation: ["Matches your sci-fi reads"],
        reason: "Matches your sci-fi reads",
        status: "recommended",
      };

      // 1. SSR renders discover_filtered_slice for length + year + series without loading state
      mockPage.url = new URL(
        "http://bookward.test/?length=short&published_after=2020&published_before=2025&series=standalone",
      );
      mockPage.shallow = null;
      const filteredSsrData = await load({
        url: mockPage.url,
        data: {
          ...createPageData(),
          recommendation_run_id: "",
          books: [],
          recommendation_genres: [],
          hydrated: { discover: true, saved: false, decisions: false, history: false },
          sources: activeSources,
          discover_filtered_slice: {
            exclude_genres: [],
            length: "short",
            published_after: 2020,
            published_before: 2025,
            series_mode: "standalone",
            items: [filteredBook],
            has_more: false,
            recommendation_run_id: "run-filtered-1",
          },
          discover_source_slice: null,
          discover_similar_slice: null,
          discover_exclude_slice: null,
          discover_source_notice: null,
        } as never,
      } as never);
      const filteredSsr = render(Page, {
        props: { data: filteredSsrData as never, form: null },
      });
      expect(filteredSsr.body).toContain("Compact Starfield");
      expect(filteredSsr.body).not.toContain("Searching recommendations");
      expect(filteredSsr.body).not.toContain("No books match these filters");

      // 2. Client hydration for single length filter and combined source+exclude+length+year+series
      // fires zero duplicate /api/recommendations fetches on mount, and clearing an invalid source preserves length.
      const singleLengthData = {
        ...createPageData(),
        recommendation_run_id: "",
        books: [],
        recommendations_has_more: false,
        recommendation_genres: [],
        hydrated: { discover: true, saved: false, decisions: false, history: false },
        recommendedCandidateCount: 1,
        sources: activeSources,
        discover_filtered_slice: {
          exclude_genres: [],
          length: "short",
          published_after: null,
          published_before: null,
          series_mode: "all",
          items: [filteredBook],
          has_more: false,
          recommendation_run_id: "run-length-1",
        },
        discover_source_slice: null,
        discover_similar_slice: null,
        discover_exclude_slice: null,
        discover_source_notice: null,
        initialSourcesView: null,
        initialSettingsView: null,
      };
      const combinedSourceData = {
        ...createPageData(),
        recommendation_run_id: "",
        books: [],
        recommendations_has_more: false,
        recommendation_genres: [],
        hydrated: { discover: true, saved: false, decisions: false, history: false },
        recommendedCandidateCount: 1,
        sources: activeSources,
        discover_source_slice: {
          source_id: 14,
          exclude_genres: ["Romance"],
          length: "short",
          published_after: 2020,
          published_before: 2025,
          series_mode: "standalone",
          items: [filteredBook],
          has_more: false,
          recommendation_run_id: "run-combined-1",
        },
        discover_filtered_slice: null,
        discover_similar_slice: null,
        discover_exclude_slice: null,
        discover_source_notice: null,
        initialSourcesView: null,
        initialSettingsView: null,
      };
      const pausedSourceWithLengthData = {
        ...createPageData(),
        recommendation_run_id: "",
        books: [],
        recommendations_has_more: false,
        recommendation_genres: [],
        hydrated: { discover: true, saved: false, decisions: false, history: false },
        recommendedCandidateCount: 1,
        sources: activeSources,
        discover_source_slice: null,
        discover_filtered_slice: null,
        discover_similar_slice: null,
        discover_exclude_slice: null,
        discover_source_notice: {
          reason: "paused",
          source_id: 19,
          label: "Paused Speculative Feed",
        },
        initialSourcesView: null,
        initialSettingsView: null,
      };

      const bundle = await compileSvelteClientBundle({
        entryFile: "src/routes/__discover_filtered_ssr_entry.ts",
        includeTailwindAndLayoutCss: false,
        files: {
          "src/routes/__discover_filtered_ssr_entry.ts": `
            import { mount, unmount } from 'svelte';
            import Page from './+page.svelte';
            import { page } from '$app/state';

            const filteredBook = ${JSON.stringify(filteredBook)};
            const scenarios = {
              singleLength: {
                url: 'http://bookward.test/?length=short',
                data: ${JSON.stringify(singleLengthData)},
              },
              combinedSource: {
                url: 'http://bookward.test/?source=14&exclude_genre=Romance&length=short&published_after=2020&published_before=2025&series=standalone',
                data: ${JSON.stringify(combinedSourceData)},
              },
              pausedSourceWithLength: {
                url: 'http://bookward.test/?source=19&length=short&series=standalone',
                data: ${JSON.stringify(pausedSourceWithLengthData)},
              },
            };

            let currentApp = null;
            window.__recommendationFetches = [];
            window.fetch = async (input) => {
              const url = new URL(typeof input === 'string' ? input : input.toString(), window.location.origin);
              if (url.pathname === '/api/recommendations') {
                window.__recommendationFetches.push(url.search);
                return new Response(
                  JSON.stringify({
                    items: [filteredBook],
                    has_more: false,
                    recommendation_run_id: 'run-client-1',
                  }),
                  { status: 200, headers: { 'content-type': 'application/json' } },
                );
              }
              return new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } });
            };
            navigator.sendBeacon = () => true;

            window.__mountScenario = (name) => {
              if (currentApp) {
                unmount(currentApp);
                currentApp = null;
              }
              window.__recommendationFetches = [];
              const scenario = scenarios[name];
              const nextUrl = new URL(scenario.url);
              window.history.replaceState({}, '', nextUrl.toString());
              page.url = nextUrl;
              page.data = scenario.data;
              const target = document.getElementById('app');
              target.innerHTML = '';
              currentApp = mount(Page, {
                target,
                props: { data: page.data, form: null },
              });
            };
          `,
        },
      });

      const session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
      try {
        await session.loadBundle(bundle);
        const result = await session.evaluate<{
          singleLengthHasBook: boolean;
          singleLengthFetchesOnMount: number;
          combinedHasBook: boolean;
          combinedFetchesOnMount: number;
          cleanedUrlSearch: string;
          cleanedHasSourceParam: boolean;
          cleanedLengthParam: string | null;
          cleanedSeriesParam: string | null;
        }>(`
          (async () => {
            window.__mountScenario('singleLength');
            await new Promise((r) => setTimeout(r, 300));
            const singleLengthHasBook = (document.body.textContent || '').includes('Compact Starfield');
            const singleLengthFetchesOnMount = window.__recommendationFetches.length;

            window.__mountScenario('combinedSource');
            await new Promise((r) => setTimeout(r, 300));
            const combinedHasBook = (document.body.textContent || '').includes('Compact Starfield');
            const combinedFetchesOnMount = window.__recommendationFetches.length;

            window.__mountScenario('pausedSourceWithLength');
            const deadline = Date.now() + 3000;
            while (
              Date.now() < deadline &&
              new URL(window.location.href).searchParams.has('source')
            ) {
              await new Promise((r) => setTimeout(r, 25));
            }
            const cleanedUrl = new URL(window.location.href);
            return {
              singleLengthHasBook,
              singleLengthFetchesOnMount,
              combinedHasBook,
              combinedFetchesOnMount,
              cleanedUrlSearch: cleanedUrl.search,
              cleanedHasSourceParam: cleanedUrl.searchParams.has('source'),
              cleanedLengthParam: cleanedUrl.searchParams.get('length'),
              cleanedSeriesParam: cleanedUrl.searchParams.get('series'),
            };
          })()
        `);

        expect(result.singleLengthHasBook).toBe(true);
        expect(result.singleLengthFetchesOnMount).toBe(0);
        expect(result.combinedHasBook).toBe(true);
        expect(result.combinedFetchesOnMount).toBe(0);
        expect(result.cleanedHasSourceParam).toBe(false);
        expect(result.cleanedLengthParam).toBe("short");
        expect(result.cleanedSeriesParam).toBe("standalone");
      } finally {
        await session.close();
      }
    },
    30_000,
  );

  it(
    "hydrates author_familiarity, release_status, genre, q, and combined Discover slices without empty flash, duplicate fetches, or genre reset",
    async () => {
      const { load } = await import("./+page.ts");
      const activeSources = [
        {
          id: 14,
          name: "Tor.com Sci-Fi",
          url: "https://example.org/tor.xml",
          kind: "web",
          lifecycle: "permanent",
          enabled: 1,
          is_default: 0,
          filters: { include_genres: [], exclude_genres: [] },
        },
        {
          id: 19,
          name: "Paused Speculative Feed",
          url: "https://example.org/paused.xml",
          kind: "rss",
          lifecycle: "permanent",
          enabled: 0,
          is_default: 0,
          filters: { include_genres: [], exclude_genres: [] },
        },
      ];
      const filteredBook = {
        id: 901,
        title: "Starlight Citadel",
        author: "N. Debut",
        cover_url: "",
        source_url: "https://example.org/starlight-citadel",
        source_id: 14,
        source_name: "Tor.com Sci-Fi",
        source_enabled: true,
        quality_status: "accepted",
        published_on: "2027-02-01",
        published_kind: "publication",
        genres: ["Fantasy"],
        series_label: null,
        score: 94,
        metadata_confidence: 0.9,
        synopsis: "Upcoming fantasy debut.",
        explanation: ["Matches your fantasy reads"],
        reason: "Matches your fantasy reads",
        status: "recommended",
      };
      const workspaceGenres = ["Fantasy", "Mystery", "Romance", "Science Fiction"];

      // 1. SSR renders combined genre + q + author_familiarity + release_status without loading/empty flash
      mockPage.url = new URL(
        "http://bookward.test/?genre=Fantasy&q=starlight&author_familiarity=new_authors&release_status=upcoming",
      );
      mockPage.shallow = null;
      const combinedSsrData = await load({
        url: mockPage.url,
        data: {
          ...createPageData(),
          recommendation_run_id: "",
          books: [],
          recommendation_genres: workspaceGenres,
          hydrated: { discover: true, saved: false, decisions: false, history: false },
          sources: activeSources,
          discover_filtered_slice: {
            q: "starlight",
            genre: "Fantasy",
            exclude_genres: [],
            length: "",
            published_after: null,
            published_before: null,
            series_mode: "all",
            author_familiarity: "new_authors",
            release_status: "upcoming",
            items: [filteredBook],
            has_more: false,
            recommendation_run_id: "run-unified-ssr-1",
          },
          discover_source_slice: null,
          discover_similar_slice: null,
          discover_exclude_slice: null,
          discover_source_notice: null,
        } as never,
      } as never);
      const combinedSsr = render(Page, {
        props: { data: combinedSsrData as never, form: null },
      });
      expect(combinedSsr.body).toContain("Starlight Citadel");
      expect(combinedSsr.body).not.toContain("Searching recommendations");
      expect(combinedSsr.body).not.toContain("No books match these filters");

      // 2. Client hydration checks across individual and combined filters + genre pickers + empty-catalog guard
      const makeScenarioData = (overrides: Record<string, unknown>) => ({
        ...createPageData(),
        recommendation_run_id: "",
        books: [],
        recommendations_has_more: false,
        recommendation_genres: workspaceGenres,
        hydrated: { discover: true, saved: false, decisions: false, history: false },
        recommendedCandidateCount: 4,
        sources: activeSources,
        discover_filtered_slice: null,
        discover_source_slice: null,
        discover_similar_slice: null,
        discover_exclude_slice: null,
        discover_source_notice: null,
        initialSourcesView: null,
        initialSettingsView: null,
        ...overrides,
      });

      const authorFamiliarityData = makeScenarioData({
        discover_filtered_slice: {
          q: "",
          genre: "",
          exclude_genres: [],
          length: "",
          published_after: null,
          published_before: null,
          series_mode: "all",
          author_familiarity: "new_authors",
          release_status: "all",
          items: [filteredBook],
          has_more: false,
          recommendation_run_id: "run-author-1",
        },
      });
      const releaseStatusData = makeScenarioData({
        discover_filtered_slice: {
          q: "",
          genre: "",
          exclude_genres: [],
          length: "",
          published_after: null,
          published_before: null,
          series_mode: "all",
          author_familiarity: "all",
          release_status: "upcoming",
          items: [filteredBook],
          has_more: false,
          recommendation_run_id: "run-release-1",
        },
      });
      const combinedGenreData = makeScenarioData({
        discover_filtered_slice: {
          q: "starlight",
          genre: "Fantasy",
          exclude_genres: [],
          length: "",
          published_after: null,
          published_before: null,
          series_mode: "all",
          author_familiarity: "new_authors",
          release_status: "upcoming",
          items: [filteredBook],
          has_more: false,
          recommendation_run_id: "run-combined-genre-1",
        },
      });
      const emptyCatalogGenreData = makeScenarioData({
        recommendation_genres: [],
        discover_filtered_slice: {
          q: "",
          genre: "Fantasy",
          exclude_genres: [],
          length: "",
          published_after: null,
          published_before: null,
          series_mode: "all",
          author_familiarity: "new_authors",
          release_status: "all",
          items: [],
          has_more: false,
          recommendation_run_id: "run-empty-catalog-1",
        },
      });

      const bundle = await compileSvelteClientBundle({
        entryFile: "src/routes/__discover_unified_ssr_entry.ts",
        includeTailwindAndLayoutCss: false,
        files: {
          "src/routes/__discover_unified_ssr_entry.ts": `
            import { mount, unmount } from 'svelte';
            import Page from './+page.svelte';
            import { page } from '$app/state';

            const filteredBook = ${JSON.stringify(filteredBook)};
            const scenarios = {
              authorFamiliarity: {
                url: 'http://bookward.test/?author_familiarity=new_authors',
                data: ${JSON.stringify(authorFamiliarityData)},
              },
              releaseStatus: {
                url: 'http://bookward.test/?release_status=upcoming',
                data: ${JSON.stringify(releaseStatusData)},
              },
              combinedGenre: {
                url: 'http://bookward.test/?genre=Fantasy&q=starlight&author_familiarity=new_authors&release_status=upcoming',
                data: ${JSON.stringify(combinedGenreData)},
              },
              emptyCatalogGenre: {
                url: 'http://bookward.test/?genre=Fantasy&author_familiarity=new_authors',
                data: ${JSON.stringify(emptyCatalogGenreData)},
              },
            };

            let currentApp = null;
            window.__recommendationFetches = [];
            window.fetch = async (input) => {
              const url = new URL(typeof input === 'string' ? input : input.toString(), window.location.origin);
              if (url.pathname === '/api/recommendations') {
                window.__recommendationFetches.push(url.search);
                return new Response(
                  JSON.stringify({
                    items: [filteredBook],
                    has_more: false,
                    recommendation_run_id: 'run-client-unexpected',
                  }),
                  { status: 200, headers: { 'content-type': 'application/json' } },
                );
              }
              return new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } });
            };
            navigator.sendBeacon = () => true;

            window.__mountScenario = (name) => {
              if (currentApp) {
                unmount(currentApp);
                currentApp = null;
              }
              window.__recommendationFetches = [];
              const scenario = scenarios[name];
              const nextUrl = new URL(scenario.url);
              window.history.replaceState({}, '', nextUrl.toString());
              page.url = nextUrl;
              page.data = scenario.data;
              const target = document.getElementById('app');
              target.innerHTML = '';
              currentApp = mount(Page, {
                target,
                props: { data: page.data, form: null },
              });
            };
          `,
        },
      });

      const session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
      try {
        await session.loadBundle(bundle);
        const result = await session.evaluate<{
          authorHasBook: boolean;
          authorFetches: number;
          releaseHasBook: boolean;
          releaseFetches: number;
          combinedHasBook: boolean;
          combinedFetches: number;
          combinedGenreValue: string;
          combinedIncludedGenres: string[];
          combinedGenreOptions: string[];
          combinedExcludeGenreOptions: string[];
          emptyCatalogFetches: number;
          emptyCatalogGenreParam: string | null;
        }>(`
          (async () => {
            window.__mountScenario('authorFamiliarity');
            await new Promise((r) => setTimeout(r, 300));
            const authorHasBook = (document.body.textContent || '').includes('Starlight Citadel');
            const authorFetches = window.__recommendationFetches.length;

            window.__mountScenario('releaseStatus');
            await new Promise((r) => setTimeout(r, 300));
            const releaseHasBook = (document.body.textContent || '').includes('Starlight Citadel');
            const releaseFetches = window.__recommendationFetches.length;

            window.__mountScenario('combinedGenre');
            await new Promise((r) => setTimeout(r, 300));
            const combinedHasBook = (document.body.textContent || '').includes('Starlight Citadel');
            const combinedFetches = window.__recommendationFetches.length;
            const selects = Array.from(document.querySelectorAll('select'));
            const labelText = (el) =>
              (el.labels?.[0]?.textContent || el.getAttribute('aria-label') || '')
                .replace(/\\s+/g, ' ')
                .trim()
                .toLowerCase();
            const genreSelect = selects.find((el) =>
              labelText(el).includes('genre for books'),
            );
            const excludeSelect = selects.find((el) =>
              labelText(el).includes('exclude genre'),
            );
            const combinedGenreValue = genreSelect ? genreSelect.value : '';
            const combinedIncludedGenres = Array.from(
              document.querySelectorAll('[data-included-genre-chip]'),
            ).map((el) => el.getAttribute('data-included-genre-chip') || '');
            const combinedGenreOptions = genreSelect
              ? Array.from(genreSelect.options).map((o) => o.value).filter(Boolean)
              : [];
            const combinedExcludeGenreOptions = excludeSelect
              ? Array.from(excludeSelect.options).map((o) => o.value).filter(Boolean)
              : [];

            window.__mountScenario('emptyCatalogGenre');
            await new Promise((r) => setTimeout(r, 300));
            const emptyCatalogFetches = window.__recommendationFetches.length;
            const emptyCatalogGenreParam = new URL(window.location.href).searchParams.get('genre');

            return {
              authorHasBook,
              authorFetches,
              releaseHasBook,
              releaseFetches,
              combinedHasBook,
              combinedFetches,
              combinedGenreValue,
              combinedIncludedGenres,
              combinedGenreOptions,
              combinedExcludeGenreOptions,
              emptyCatalogFetches,
              emptyCatalogGenreParam,
            };
          })()
        `);

        expect(result.authorHasBook).toBe(true);
        expect(result.authorFetches).toBe(0);
        expect(result.releaseHasBook).toBe(true);
        expect(result.releaseFetches).toBe(0);
        expect(result.combinedHasBook).toBe(true);
        expect(result.combinedFetches).toBe(0);
        expect(result.combinedGenreValue).toBe("");
        expect(result.combinedIncludedGenres).toEqual(["Fantasy"]);
        expect(result.combinedGenreOptions).toEqual(
          workspaceGenres.filter((genre) => genre !== "Fantasy"),
        );
        expect(result.combinedExcludeGenreOptions).toEqual(workspaceGenres);
        expect(result.emptyCatalogFetches).toBe(0);
        expect(result.emptyCatalogGenreParam).toBe("Fantasy");
      } finally {
        await session.close();
      }
    },
    30_000,
  );

  it("renders filtered Shortlist copy and Clear filters on SSR for owned_only, book_format, and on_loan_only", async () => {
    const makeSavedBook = (
      id: number,
      title: string,
      overrides: Record<string, unknown> = {},
    ) => ({
      id,
      recommendation_run_id: "run-saved-filters",
      title,
      author: "Shortlist Author",
      cover_url: "",
      source_url: `https://example.com/saved-${id}`,
      source_id: 1,
      source_name: "Curated",
      source_enabled: true,
      quality_status: "accepted",
      published_on: "2024-06-01",
      published_kind: "publication",
      genres: ["Fantasy"],
      series_label: null,
      score: 88,
      metadata_confidence: 0.9,
      synopsis: "Saved book synopsis.",
      explanation: [],
      reason: "Saved",
      status: "saved",
      owned: false,
      book_format: "ebook",
      active_loan: null,
      ...overrides,
    });

    const nonMatchingBooks = [
      makeSavedBook(8101, "Plain Ebook One"),
      makeSavedBook(8102, "Plain Ebook Two"),
    ];

    for (const query of [
      "owned_only=1",
      "book_format=audiobook",
      "on_loan_only=1",
      "on_hold_only=1",
    ]) {
      mockPage.url = new URL(`http://bookward.test/?view=saved&${query}`);
      mockPage.shallow = null;
      const zeroMatchData = await load({
        url: mockPage.url,
        data: {
          ...createPageData(),
          books: nonMatchingBooks,
        } as never,
      } as never);
      const { body: zeroMatchBody } = render(Page, {
        props: { data: zeroMatchData as never, form: null },
      });

      expect(zeroMatchBody).toContain("No shortlist books match these filters");
      expect(zeroMatchBody).toContain("data-clear-filters");
      expect(zeroMatchBody).not.toContain("You are all caught up");
    }

    // Edge case: empty shortlist keeps rendering "Your shortlist is empty" without Clear filters.
    mockPage.url = new URL("http://bookward.test/?view=saved&owned_only=1");
    mockPage.shallow = null;
    const emptyShortlistData = await load({
      url: mockPage.url,
      data: {
        ...createPageData(),
        books: [],
      } as never,
    } as never);
    const { body: emptyShortlistBody } = render(Page, {
      props: { data: emptyShortlistData as never, form: null },
    });

    expect(emptyShortlistBody).toContain("Your shortlist is empty");
    expect(emptyShortlistBody).not.toContain("data-clear-filters");
  });

  it(
    "announces Shortlist 'of N' status counts and resets DNF Revisit later and imported DNF items via Clear filters",
    async () => {
      const makeSavedBook = (
        id: number,
        title: string,
        overrides: Record<string, unknown> = {},
      ) => ({
        id,
        recommendation_run_id: "run-saved-filters",
        title,
        author: "Shortlist Author",
        cover_url: "",
        source_url: `https://example.com/saved-${id}`,
        source_id: 1,
        source_name: "Curated",
        source_enabled: true,
        quality_status: "accepted",
        published_on: "2024-06-01",
        published_kind: "publication",
        genres: ["Fantasy"],
        series_label: null,
        score: 88,
        metadata_confidence: 0.9,
        synopsis: "Saved book synopsis.",
        explanation: [],
        reason: "Saved",
        status: "saved",
        owned: false,
        book_format: "ebook",
        active_loan: null,
        ...overrides,
      });

      const shortlistPartialData = {
        ...createPageData(),
        books: [
          makeSavedBook(8201, "Matching Shortlist Book", {
            owned: true,
            book_format: "audiobook",
            active_loan: {
              id: 42,
              book_id: 8201,
              borrower_name: "Alex",
              lent_at: "2026-01-10",
              due_at: null,
              notes: "",
              returned_at: null,
            },
          }),
          makeSavedBook(8202, "Other Shortlist Book"),
        ],
      };

      const localDnfBook = {
        id: 8301,
        recommendation_run_id: "",
        title: "Local Non-Revisit DNF",
        author: "Local Author",
        cover_url: "",
        source_url: "https://example.com/local-dnf",
        source_id: null,
        source_name: "Curated",
        source_enabled: true,
        quality_status: "accepted",
        published_on: "2024-02-01",
        published_kind: "publication",
        genres: ["Mystery"],
        series_label: null,
        score: 52,
        metadata_confidence: 0.9,
        synopsis: "Local DNF synopsis.",
        explanation: [],
        reason: "Did not finish",
        status: "dnf",
        dnf_reason: "not_for_me",
        affects_taste: true,
      };
      const importedDnfItem = {
        id: 8302,
        source: "goodreads",
        source_label: "Goodreads",
        shelf_slug: "did-not-finish",
        title: "Imported Tracker DNF",
        author: "Tracker Author",
        additional_authors: "",
        added_at: "2026-01-05T00:00:00Z",
        updated_at: "2026-01-05T00:00:00Z",
      };
      const dnfData = {
        ...createPageData(),
        decisions: [localDnfBook],
        decisions_has_more: false,
        decision_slice: {
          status: "dnf",
          items: [localDnfBook],
          has_more: false,
        },
      };

      const bundle = await compileSvelteClientBundle({
        entryFile: "src/routes/__shortlist_and_dnf_filters_entry.ts",
        includeTailwindAndLayoutCss: false,
        files: {
          "src/routes/__shortlist_and_dnf_filters_entry.ts": `
            import { mount, unmount } from 'svelte';
            import Page from './+page.svelte';
            import { page } from '$app/state';

            const shortlistPartialData = ${JSON.stringify(shortlistPartialData)};
            const localDnfBook = ${JSON.stringify(localDnfBook)};
            const importedDnfItem = ${JSON.stringify(importedDnfItem)};
            const dnfData = ${JSON.stringify(dnfData)};

            window.fetch = async (input) => {
              const url = new URL(typeof input === 'string' ? input : input.toString(), window.location.origin);
              if (url.pathname === '/api/shelves' && url.searchParams.get('shelf') === 'did-not-finish') {
                return new Response(
                  JSON.stringify({ items: [importedDnfItem] }),
                  { status: 200, headers: { 'content-type': 'application/json' } },
                );
              }
              if (url.pathname === '/api/recommendations') {
                const status = url.searchParams.get('status');
                return new Response(
                  JSON.stringify({
                    items: status === 'dnf' ? [localDnfBook] : [],
                    has_more: false,
                  }),
                  { status: 200, headers: { 'content-type': 'application/json' } },
                );
              }
              return new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } });
            };
            navigator.sendBeacon = () => true;

            let currentApp = null;
            window.__mountView = (urlStr, dataObj) => {
              if (currentApp) {
                unmount(currentApp);
                currentApp = null;
              }
              const nextUrl = new URL(urlStr);
              window.history.replaceState({}, '', nextUrl.toString());
              page.url = nextUrl;
              page.data = dataObj;
              const target = document.getElementById('app');
              target.innerHTML = '';
              currentApp = mount(Page, {
                target,
                props: { data: page.data, form: null },
              });
            };
            window.__shortlistPartialData = shortlistPartialData;
            window.__dnfData = dnfData;
          `,
        },
      });

      const session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
      try {
        await session.loadBundle(bundle);
        const result = await session.evaluate<{
          ownedStatus: string;
          formatStatus: string;
          loanStatus: string;
          initialHasLocal: boolean;
          initialHasImported: boolean;
          filteredPressed: string | null;
          filteredHasLocal: boolean;
          filteredHasImported: boolean;
          filteredHasEmptyHeading: boolean;
          filteredHasClearButton: boolean;
          filteredStatus: string;
          passedTabHasNoPassedHeading: boolean;
          passedTabHasClearButton: boolean;
          resetPressed: string | null;
          resetHasClearButton: boolean;
          resetHasLocal: boolean;
          resetHasImported: boolean;
        }>(`
          (async () => {
            const wait = (ms) => new Promise((r) => setTimeout(r, ms));
            const waitFor = async (predicate, timeoutMs = 2000) => {
              const start = Date.now();
              while (Date.now() - start < timeoutMs) {
                if (predicate()) return true;
                await wait(50);
              }
              return predicate();
            };
            const liveStatuses = () =>
              Array.from(document.querySelectorAll('[role="status"]'))
                .map((el) => (el.textContent || '').trim())
                .filter(Boolean)
                .join(' | ');

            // 1. Shortlist partial-match live status for owned_only, book_format, on_loan_only
            window.__mountView('http://bookward.test/?view=saved', window.__shortlistPartialData);
            await wait(250);

            const clickButtonText = (label) => {
              const btn = Array.from(document.querySelectorAll('button')).find(
                (el) => (el.textContent || '').replace(/\\s+/g, ' ').trim() === label,
              );
              btn?.click();
            };

            // Show the optional ownership and format filters
            document.querySelector('[data-shortlist-filter-menu]').click();
            await waitFor(() => Boolean(document.querySelector('#shortlist-filter-menu')));
            for (const id of ['availability', 'format']) {
              document.querySelector('[data-shortlist-filter-option="' + id + '"]').click();
            }
            await waitFor(() => Boolean(document.querySelector('[data-shortlist-owned-only]')));

            // Toggle Owned only
            clickButtonText('Owned only');
            await waitFor(() => liveStatuses().includes('Showing 1 of 2 shortlist books.'));
            const ownedStatus = liveStatuses();
            clickButtonText('Owned only');
            await wait(350);

            // Select Audiobook format
            const formatSelect = Array.from(document.querySelectorAll('select')).find((el) => {
              const label = (el.labels?.[0]?.textContent || el.getAttribute('aria-label') || '').toLowerCase();
              return label.includes('format');
            });
            if (formatSelect) {
              formatSelect.value = 'audiobook';
              formatSelect.dispatchEvent(new Event('change', { bubbles: true }));
            }
            await waitFor(() => liveStatuses().includes('Showing 1 of 2 shortlist books.'));
            const formatStatus = liveStatuses();
            if (formatSelect) {
              formatSelect.value = '';
              formatSelect.dispatchEvent(new Event('change', { bubbles: true }));
            }
            await wait(350);

            // Toggle On loan
            document.querySelector('[data-shortlist-on-loan-only]')?.click();
            await waitFor(() => liveStatuses().includes('Showing 1 of 2 shortlist books.'));
            const loanStatus = liveStatuses();

            // 2. Decisions > Did not finish with Revisit later + imported tracker DNF items
            window.__mountView('http://bookward.test/?view=decisions&filter=dnf', window.__dnfData);
            await waitFor(() => (document.body.textContent || '').includes('Imported Tracker DNF'));

            const initialText = document.body.textContent || '';
            const initialHasLocal = initialText.includes('Local Non-Revisit DNF');
            const initialHasImported = initialText.includes('Imported Tracker DNF');

            const revisitBtn = document.querySelector('[data-dnf-revisit-filter]');
            revisitBtn.click();
            await waitFor(() => Boolean(document.querySelector('[data-clear-filters]')));
            await waitFor(() => liveStatuses().includes('No books match these filters.'));

            const filteredText = document.body.textContent || '';
            const filteredPressed = revisitBtn.getAttribute('aria-pressed');
            const filteredHasLocal = filteredText.includes('Local Non-Revisit DNF');
            const filteredHasImported = filteredText.includes('Imported Tracker DNF');
            const filteredHasEmptyHeading = filteredText.includes('No books match these filters');
            const filteredHasClearButton = Boolean(document.querySelector('[data-clear-filters]'));
            const filteredStatus = liveStatuses();

            // Switching to Passed while dnfRevisitLaterOnly is true must not mark Passed as filtered
            clickButtonText('Passed');
            await waitFor(() => (document.body.textContent || '').includes('No passed books'));
            const passedText = document.body.textContent || '';
            const passedTabHasNoPassedHeading = passedText.includes('No passed books');
            const passedTabHasClearButton = Boolean(document.querySelector('[data-clear-filters]'));

            // Return to Did not finish and click Clear filters
            clickButtonText('Did not finish');
            await waitFor(() => Boolean(document.querySelector('[data-clear-filters]')));
            const clearBtn = document.querySelector('[data-clear-filters]');
            clearBtn.click();
            await waitFor(
              () =>
                (document.body.textContent || '').includes('Local Non-Revisit DNF') &&
                (document.body.textContent || '').includes('Imported Tracker DNF'),
            );

            const resetText = document.body.textContent || '';
            const resetRevisitBtn = document.querySelector('[data-dnf-revisit-filter]');
            return {
              ownedStatus,
              formatStatus,
              loanStatus,
              initialHasLocal,
              initialHasImported,
              filteredPressed,
              filteredHasLocal,
              filteredHasImported,
              filteredHasEmptyHeading,
              filteredHasClearButton,
              filteredStatus,
              passedTabHasNoPassedHeading,
              passedTabHasClearButton,
              resetPressed: resetRevisitBtn ? resetRevisitBtn.getAttribute('aria-pressed') : null,
              resetHasClearButton: Boolean(document.querySelector('[data-clear-filters]')),
              resetHasLocal: resetText.includes('Local Non-Revisit DNF'),
              resetHasImported: resetText.includes('Imported Tracker DNF'),
            };
          })()
        `);

        expect(result.ownedStatus).toContain("Showing 1 of 2 shortlist books.");
        expect(result.formatStatus).toContain("Showing 1 of 2 shortlist books.");
        expect(result.loanStatus).toContain("Showing 1 of 2 shortlist books.");
        expect(result.initialHasLocal).toBe(true);
        expect(result.initialHasImported).toBe(true);
        expect(result.filteredPressed).toBe("true");
        expect(result.filteredHasLocal).toBe(false);
        expect(result.filteredHasImported).toBe(false);
        expect(result.filteredHasEmptyHeading).toBe(true);
        expect(result.filteredHasClearButton).toBe(true);
        expect(result.filteredStatus).toContain("No books match these filters.");
        expect(result.passedTabHasNoPassedHeading).toBe(true);
        expect(result.passedTabHasClearButton).toBe(false);
        expect(result.resetPressed).toBe("false");
        expect(result.resetHasClearButton).toBe(false);
        expect(result.resetHasLocal).toBe(true);
        expect(result.resetHasImported).toBe(true);
      } finally {
        await session.close();
      }
    },
    30_000,
  );
});
