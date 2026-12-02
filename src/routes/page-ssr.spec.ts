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

  it("renders hydrated 24-item maybe_later and rejected slices on first SSR paint with status-scoped genres", async () => {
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

    const deferredRaw = {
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
    const deferredData = await load({
      url: mockPage.url,
      data: deferredRaw as never,
    } as never);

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
    const passedRaw = {
      ...deferredRaw,
      decision_slice: {
        status: "rejected" as const,
        items: Array.from({ length: 24 }, (_, idx) =>
          makeBook(300 + idx, "rejected", `Hydrated Passed ${idx + 1}`, "Noir"),
        ),
        has_more: false,
      },
    };
    const passedData = await load({
      url: mockPage.url,
      data: passedRaw as never,
    } as never);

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

  it("renders a loading state instead of a false empty state when SSR lacks a hydrated status slice", async () => {
    mockPage.url = new URL("http://bookward.test/?view=decisions&filter=maybe_later");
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

    expect(body).toContain("Loading past decisions");
    expect(body).not.toContain("No deferred books");
  });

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
    expect(disconnectedShortlist).toContain("Set up Librarr");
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
  });
});
