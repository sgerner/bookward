import { describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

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
      "afterword_engine.auth_admin release-hold",
    );
    expect(persistedRender.body).toContain(
      "Snapshot this current database while keeping the recovery hold active",
    );
    expect(persistedRender.body).toContain('name="confirmRecoveryHold"');
    expect(persistedRender.body).not.toContain("?/dismissRecoveryHold");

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
              'button[aria-label="Find in Librarr: Digest Pick Alpha by Writer Alpha"]',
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
              'button[aria-label="Find in Librarr: Shortlisted Acquisition Pick by Archive Author"]',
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
          } as never,
        } as never)) as never,
        form: null,
      },
    }).body;
    expect(decisionsAllPagedSsr).toContain("More past decisions available");
    expect(decisionsAllPagedSsr).toContain("Load more decisions");
    expect(decisionsAllPagedSsr).not.toContain("No past decisions");

    mockPage.url = new URL("http://bookward.test/?view=decisions&filter=maybe_later");
    mockPage.shallow = null;
    const deferredPagedSsr = render(Page, {
      props: {
        data: (await load({
          url: mockPage.url,
          data: {
            ...createPageData(),
            decisions: [],
            decisions_has_more: true,
          } as never,
        } as never)) as never,
        form: null,
      },
    }).body;
    expect(deferredPagedSsr).toContain("More deferred books available");
    expect(deferredPagedSsr).toContain("Load more decisions");
    expect(deferredPagedSsr).not.toContain("No deferred books");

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
          } as never,
        } as never)) as never,
        form: null,
      },
    }).body;
    expect(rejectedPagedSsr).toContain("More passed books available");
    expect(rejectedPagedSsr).toContain("Load more decisions");
    expect(rejectedPagedSsr).not.toContain("No passed books");
  });
});
