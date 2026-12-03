import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { EngineError } from "#lib/server/engine.js";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../../lib/components/svelte-dom-test-harness";

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import * as collectionRoute from "./reading-history/+server";
import { PUT } from "./reading-history/[id]/+server";

afterEach(() => vi.clearAllMocks());

describe("reading-history endpoints", () => {
  it("loads reading history items via GET on /api/reading-history and exposes no collection write route", async () => {
    expect("PUT" in collectionRoute).toBe(false);

    engineMock.mockResolvedValue([
      {
        id: 3,
        title: "The Left Hand of Darkness",
        author: "Ursula K. Le Guin",
        rating: null,
        read_at: "2026-10-01",
        source: "manual",
        created_at: "2026-10-01T12:00:00Z",
        rank_score: 88.2,
        algorithm_score: null,
        algorithm_explanation: [],
        metadata_confidence: null,
      },
    ]);

    const response = await collectionRoute.GET({} as never);
    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history");
    expect(await response.json()).toEqual({
      items: [
        expect.objectContaining({
          id: 3,
          title: "The Left Hand of Darkness",
          rating: null,
        }),
      ],
    });
  });

  it("updates and clears ratings via PUT on /api/reading-history/[id]", async () => {
    engineMock.mockResolvedValueOnce({
      id: 3,
      title: "The Left Hand of Darkness",
      author: "Ursula K. Le Guin",
      rating: 5,
      read_at: "2026-10-01",
      source: "manual",
      created_at: "2026-10-01T12:00:00Z",
      job_id: "job-score-1",
    });

    const putResponse = await PUT({
      params: { id: "3" },
      request: new Request("http://bookward.test/api/reading-history/3", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ rating: 5 }),
      }),
    } as never);

    expect(putResponse.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/3", {
      method: "PUT",
      body: JSON.stringify({ rating: 5 }),
    });
    expect(await putResponse.json()).toEqual({
      item: {
        id: 3,
        title: "The Left Hand of Darkness",
        author: "Ursula K. Le Guin",
        rating: 5,
        read_at: "2026-10-01",
        source: "manual",
        created_at: "2026-10-01T12:00:00Z",
      },
      job_id: "job-score-1",
    });

    engineMock.mockResolvedValueOnce({
      id: 3,
      title: "The Left Hand of Darkness",
      author: "Ursula K. Le Guin",
      rating: null,
      read_at: "2026-10-01",
      source: "manual",
      created_at: "2026-10-01T12:00:00Z",
      job_id: "job-score-1",
    });

    const clearResponse = await PUT({
      params: { id: "3" },
      request: new Request("http://bookward.test/api/reading-history/3", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ rating: null }),
      }),
    } as never);

    expect(clearResponse.status).toBe(200);
    expect(engineMock).toHaveBeenLastCalledWith("/api/reading-history/3", {
      method: "PUT",
      body: JSON.stringify({ rating: null }),
    });
    expect(await clearResponse.json()).toEqual({
      item: expect.objectContaining({ id: 3, rating: null }),
      job_id: "job-score-1",
    });
  });

  it("coerces valid digit strings and rejects invalid IDs, missing rating keys, empty strings, or out-of-range ratings with 400", async () => {
    engineMock.mockResolvedValue({
      id: 12,
      title: "Piranesi",
      author: "Susanna Clarke",
      rating: 4,
      read_at: null,
      source: "goodreads_csv",
      created_at: "2026-09-10T00:00:00Z",
      job_id: "job-score-2",
    });

    const response = await PUT({
      params: { id: "12" },
      request: new Request("http://bookward.test/api/reading-history/12", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ rating: "4" }),
      }),
    } as never);

    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/12", {
      method: "PUT",
      body: JSON.stringify({ rating: 4 }),
    });

    for (const badBody of [
      {},
      { rating: "" },
      { rating: "   " },
      { rating: 0 },
      { rating: 0.1 },
      { rating: 3.3 },
      { rating: 5.25 },
      { rating: 6 },
      { rating: true },
      { rating: "five" },
    ]) {
      const badRatingResponse = await PUT({
        params: { id: "12" },
        request: new Request("http://bookward.test/api/reading-history/12", {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(badBody),
        }),
      } as never);
      expect(badRatingResponse.status).toBe(400);
    }

    for (const badId of ["0", "-3", "abc"]) {
      const badIdResponse = await PUT({
        params: { id: badId },
        request: new Request(`http://bookward.test/api/reading-history/${badId}`, {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ rating: 3 }),
        }),
      } as never);
      expect(badIdResponse.status).toBe(400);
    }

    expect(engineMock).toHaveBeenCalledTimes(1);
  });

  it("accepts quarter-star 0.25-increment ratings via PUT on /api/reading-history/[id]", async () => {
    engineMock.mockResolvedValueOnce({
      id: 12,
      title: "Piranesi",
      author: "Susanna Clarke",
      rating: 3.75,
      read_at: null,
      source: "storygraph_csv",
      created_at: "2026-09-10T00:00:00Z",
      job_id: "job-score-3",
    });

    const quarterStarResponse = await PUT({
      params: { id: "12" },
      request: new Request("http://bookward.test/api/reading-history/12", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ rating: 3.75 }),
      }),
    } as never);

    expect(quarterStarResponse.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/12", {
      method: "PUT",
      body: JSON.stringify({ rating: 3.75 }),
    });
    expect(await quarterStarResponse.json()).toEqual({
      item: expect.objectContaining({ id: 12, rating: 3.75 }),
      job_id: "job-score-3",
    });
  });

  it("forwards upstream engine errors and statuses for client rollback", async () => {
    engineMock.mockRejectedValue(new EngineError("Read entry not found", 404));

    const response = await PUT({
      params: { id: "999" },
      request: new Request("http://bookward.test/api/reading-history/999", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ rating: 5 }),
      }),
    } as never);

    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ message: "Read entry not found" });
  });

  it("updates and clears completion dates via PUT on /api/reading-history/[id] and rejects blank or future dates", async () => {
    engineMock.mockResolvedValueOnce({
      id: 15,
      title: "Station Eleven",
      author: "Emily St. John Mandel",
      rating: 4,
      read_at: "2025-11-04",
      source: "manual",
      created_at: "2025-11-04T00:00:00Z",
      job_id: "job-score-3",
    });

    const updateDateResponse = await PUT({
      params: { id: "15" },
      request: new Request("http://bookward.test/api/reading-history/15", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ read_at: "2025-11-04" }),
      }),
    } as never);

    expect(updateDateResponse.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/15", {
      method: "PUT",
      body: JSON.stringify({ read_at: "2025-11-04" }),
    });
    expect(await updateDateResponse.json()).toEqual({
      item: expect.objectContaining({ id: 15, read_at: "2025-11-04", source: "manual" }),
      job_id: "job-score-3",
    });

    engineMock.mockResolvedValueOnce({
      id: 15,
      title: "Station Eleven",
      author: "Emily St. John Mandel",
      rating: 4,
      read_at: "2024-06",
      source: "manual",
      created_at: "2025-11-04T00:00:00Z",
      job_id: "job-score-3a",
    });
    const partialDateResponse = await PUT({
      params: { id: "15" },
      request: new Request("http://bookward.test/api/reading-history/15", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ read_at: "2024/06", timezone: "UTC" }),
      }),
    } as never);

    expect(partialDateResponse.status).toBe(200);
    expect(engineMock).toHaveBeenLastCalledWith("/api/reading-history/15", {
      method: "PUT",
      body: JSON.stringify({ read_at: "2024-06", timezone: "UTC" }),
    });
    expect(await partialDateResponse.json()).toEqual({
      item: expect.objectContaining({ id: 15, read_at: "2024-06" }),
      job_id: "job-score-3a",
    });

    engineMock.mockResolvedValueOnce({
      id: 15,
      title: "Station Eleven",
      author: "Emily St. John Mandel",
      rating: 4,
      read_at: null,
      source: "manual_history",
      created_at: "2025-11-04T00:00:00Z",
      job_id: "job-score-4",
    });

    const clearDateResponse = await PUT({
      params: { id: "15" },
      request: new Request("http://bookward.test/api/reading-history/15", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ read_at: null }),
      }),
    } as never);

    expect(clearDateResponse.status).toBe(200);
    expect(engineMock).toHaveBeenLastCalledWith("/api/reading-history/15", {
      method: "PUT",
      body: JSON.stringify({ read_at: null }),
    });
    expect(await clearDateResponse.json()).toEqual({
      item: expect.objectContaining({ id: 15, read_at: null, source: "manual_history" }),
      job_id: "job-score-4",
    });

    for (const badDateBody of [
      { read_at: "" },
      { read_at: "   " },
      { read_at: "not-a-date" },
      { read_at: "2025-02-30" },
      { read_at: "2099-01-01" },
      { read_at: "9999-12" },
      { read_at: 12345 },
    ]) {
      const badDateResponse = await PUT({
        params: { id: "15" },
        request: new Request("http://bookward.test/api/reading-history/15", {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(badDateBody),
        }),
      } as never);
      expect(badDateResponse.status).toBe(400);
    }

    expect(engineMock).toHaveBeenCalledTimes(3);
  });

  it("validates PUT read_at against caller IANA timezone across UTC midnight", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-11-26T20:30:00Z"));
    try {
      engineMock.mockImplementation(async (_path: string, init?: RequestInit) => {
        const parsed = JSON.parse(String(init?.body ?? "{}")) as {
          read_at: string | null;
        };
        return {
          id: 15,
          title: "Station Eleven",
          author: "Emily St. John Mandel",
          rating: 4,
          read_at: parsed.read_at,
          source: "manual",
          created_at: "2026-11-26T20:30:00Z",
          job_id: "job-tz",
        };
      });

      for (const tz of ["Asia/Tokyo", "Pacific/Auckland"]) {
        const okRes = await PUT({
          params: { id: "15" },
          request: new Request("http://bookward.test/api/reading-history/15", {
            method: "PUT",
            headers: { "content-type": "application/json" },
            body: JSON.stringify({ read_at: "2026-11-27", timezone: tz }),
          }),
        } as never);
        expect(okRes.status).toBe(200);
        expect(engineMock).toHaveBeenLastCalledWith("/api/reading-history/15", {
          method: "PUT",
          body: JSON.stringify({ read_at: "2026-11-27", timezone: tz }),
        });
      }

      const laFutureRes = await PUT({
        params: { id: "15" },
        request: new Request("http://bookward.test/api/reading-history/15", {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            read_at: "2026-11-27",
            timezone: "America/Los_Angeles",
          }),
        }),
      } as never);
      expect(laFutureRes.status).toBe(400);

      const tomorrowRes = await PUT({
        params: { id: "15" },
        request: new Request("http://bookward.test/api/reading-history/15", {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            read_at: "2026-11-28",
            timezone: "Pacific/Auckland",
          }),
        }),
      } as never);
      expect(tomorrowRes.status).toBe(400);
      expect(engineMock).toHaveBeenCalledTimes(2);

      // West of UTC after UTC midnight: 2026-11-27T03:30:00Z is still 2026-11-26 in America/Los_Angeles.
      vi.setSystemTime(new Date("2026-11-27T03:30:00Z"));
      const laSameDayRes = await PUT({
        params: { id: "15" },
        request: new Request("http://bookward.test/api/reading-history/15", {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({
            read_at: "2026-11-26",
            timezone: "America/Los_Angeles",
          }),
        }),
      } as never);
      expect(laSameDayRes.status).toBe(200);
      expect(engineMock).toHaveBeenLastCalledWith("/api/reading-history/15", {
        method: "PUT",
        body: JSON.stringify({
          read_at: "2026-11-26",
          timezone: "America/Los_Angeles",
        }),
      });
    } finally {
      vi.useRealTimers();
    }
  });
});

describe("+page.svelte reading history dates & recent reads integration (Chromium CDP)", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "virtual-page-dates-entry.ts",
      files: {
        "virtual-page-dates-entry.ts": `
          import { mount, flushSync } from 'svelte';
          import ReaderPage from './src/routes/+page.svelte';

          const RealDate = Date;
          let fakeNowMs = RealDate.parse('2026-11-27T07:55:00Z'); // 2026-11-26 23:55 PST
          class MockDate extends RealDate {
            constructor(...args) {
              if (args.length === 0) {
                super(fakeNowMs);
              } else {
                // @ts-ignore
                super(...args);
              }
            }
            static now() {
              return fakeNowMs;
            }
          }
          // @ts-ignore
          window.Date = MockDate;
          // @ts-ignore
          window.__setFakeNow = (iso) => {
            fakeNowMs = RealDate.parse(iso);
          };

          const discoverBooks = [
            {
              id: 101,
              title: 'The Left Hand of Darkness',
              author: 'Ursula K. Le Guin',
              synopsis: 'An envoy visits Winter.',
              cover_url: '',
              source_url: '',
              published_on: '1969-03-01',
              published_kind: 'published',
              genres: ['Science Fiction'],
              score: 91,
              metadata_confidence: 0.95,
              reason: 'Speculative anthropology.',
              status: 'recommended',
              source: 'Bookward Curated',
              recommendation_run_id: 'run-1',
            },
          ];

          const readingItems = [
            {
              id: 301,
              title: 'Station Eleven',
              author: 'Emily St. John Mandel',
              rating: 4,
              read_at: '2026-10-01',
              source: 'manual',
              created_at: '2026-10-01T12:00:00Z',
              rank_score: 92,
              algorithm_score: 88.5,
              algorithm_explanation: ['Initial affinity'],
              metadata_confidence: 0.95,
            },
            {
              id: 302,
              title: 'Piranesi',
              author: 'Susanna Clarke',
              rating: 5,
              read_at: '2026-05-10',
              source: 'manual',
              created_at: '2026-05-10T12:00:00Z',
              rank_score: 85,
              algorithm_score: 84.0,
              algorithm_explanation: ['Atmospheric mystery'],
              metadata_confidence: 0.9,
            },
            {
              id: 303,
              title: 'The Tombs of Atuan',
              author: 'Ursula K. Le Guin',
              rating: 5,
              read_at: '2024-06',
              source: 'storygraph_csv',
              created_at: '2026-01-10T12:00:00Z',
              rank_score: 80,
              algorithm_score: 82.0,
              algorithm_explanation: ['Earthsea cycle'],
              metadata_confidence: 0.9,
            },
          ];

          // @ts-ignore
          window.__putCalls = [];
          // @ts-ignore
          window.__nextPutMode = 'immediate';
          // @ts-ignore
          window.__rejectPendingPut = null;

          window.fetch = async (input, init) => {
            const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
            const parsed = new URL(rawUrl, 'http://bookward.test');
            const method = (init?.method ?? 'GET').toUpperCase();

            if (parsed.pathname === '/api/reading-history' && method === 'GET') {
              return new Response(JSON.stringify({ items: readingItems }), {
                status: 200,
                headers: { 'content-type': 'application/json' },
              });
            }
            if (parsed.pathname === '/api/reading-history/scores') {
              return new Response(
                JSON.stringify({
                  scores: [
                    {
                      id: 301,
                      algorithm_score: 96.2,
                      algorithm_explanation: ['Refreshed background score'],
                      metadata_confidence: 0.95,
                    },
                    {
                      id: 302,
                      algorithm_score: 84.0,
                      algorithm_explanation: ['Atmospheric mystery'],
                      metadata_confidence: 0.9,
                    },
                    {
                      id: 303,
                      algorithm_score: 82.0,
                      algorithm_explanation: ['Earthsea cycle'],
                      metadata_confidence: 0.9,
                    },
                  ],
                }),
                { status: 200, headers: { 'content-type': 'application/json' } },
              );
            }
            if (parsed.pathname.startsWith('/api/reading-history/') && method === 'PUT') {
              const id = Number(parsed.pathname.split('/').pop());
              const body = JSON.parse(String(init?.body ?? '{}'));
              // @ts-ignore
              window.__putCalls.push({ id, body });

              if ('rating' in body) {
                const target = readingItems.find((entry) => entry.id === id);
                return new Response(
                  JSON.stringify({
                    item: { ...target, rating: body.rating },
                    job_id: null,
                  }),
                  { status: 200, headers: { 'content-type': 'application/json' } },
                );
              }

              // @ts-ignore
              if (window.__nextPutMode === 'deferred-fail') {
                return await new Promise((resolve) => {
                  // @ts-ignore
                  window.__rejectPendingPut = () => {
                    resolve(
                      new Response(JSON.stringify({ message: 'Simulated save failure' }), {
                        status: 500,
                        headers: { 'content-type': 'application/json' },
                      }),
                    );
                  };
                });
              }

              const target = readingItems.find((entry) => entry.id === id);
              const nextSource = body.read_at === null ? 'manual_history' : 'manual';
              return new Response(
                JSON.stringify({
                  item: {
                    ...target,
                    read_at: body.read_at,
                    source: nextSource,
                  },
                  job_id: null,
                }),
                { status: 200, headers: { 'content-type': 'application/json' } },
              );
            }
            return new Response(JSON.stringify({ items: discoverBooks, has_more: false }), {
              status: 200,
              headers: { 'content-type': 'application/json' },
            });
          };

          const data = {
            user: {
              id: 1,
              username: 'reader',
              display_name: 'Reader',
              role: 'admin',
              profile_id: 'legacy',
              must_change_password: false,
              auth_methods: ['password'],
            },
            recommendation_run_id: 'run-1',
            books: discoverBooks,
            recommendations_has_more: false,
            recommendation_genres: ['Science Fiction'],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: readingItems.map((r) => ({
              id: r.id,
              title: r.title,
              author: r.author,
              rating: r.rating,
              read_at: r.read_at,
              source: r.source,
              created_at: r.created_at,
            })),
            readCount: readingItems.length,
            backupStatus: {
              enabled: false,
              interval_hours: 0,
              retention_count: 0,
              last_success_at: null,
              last_error: null,
              next_backup_at: null,
              backups: [],
            },
            digestReview: { requested: false, ids: [], books: [] },
            catalogQuality: null,
            sources: [],
            profile: {
              goodreads_url: '',
              goodreads_rss_last_sync_at: '',
              goodreads_rss_last_status: '',
              goodreads_rss_last_attempt_at: '',
              goodreads_rss_last_error: '',
              default_source_enabled: 1,
              librar_url: '',
              librar_connected: 0,
              embedding_backend: 'local',
              embedding_model: 'hashing-768',
              embedding_url: '',
              embedding_api_key_set: false,
              librarr_url: '',
              librarr_api_key_set: false,
              librarr_media_type: 'ebook',
              source_sync_interval_hours: 24,
              digest: {
                enabled: false,
                channels: [],
                day: 1,
                time: '08:00',
                timezone: 'UTC',
                minimum_score: 75,
                maximum_books: 5,
                only_new: true,
                app_url: 'http://bookward.test',
                discord_webhook_set: false,
                email_to: '',
                email_from: '',
                smtp_host: '',
                smtp_port: 587,
                smtp_security: 'starttls',
                smtp_username_set: false,
                smtp_password_set: false,
                last_period: '',
                last_delivery: null,
              },
              api_tokens: [],
            },
          };

          mount(ReaderPage, {
            target: document.getElementById('app')!,
            props: { data, form: null },
          });
          // @ts-ignore
          window.__flush = flushSync;
        `,
      },
    });
    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.send("Emulation.setTimezoneOverride", {
      timezoneId: "America/Los_Angeles",
    });
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  it("verifies calendar and partial date rendering across timezones, Save date disabled/validation states, local-midnight boundary refresh, Recent reads ordering, and field-scoped rollback", async () => {
    // Navigate to History -> Read
    await session.evaluate(`
      (async () => {
        const navBtn = [...document.querySelectorAll('header nav button')].find((b) =>
          (b.textContent ?? '').includes('History'),
        );
        navBtn.click();
        window.__flush();
        const readTabBtn = [...document.querySelectorAll('section[aria-label="History filters"] button')].find((b) =>
          (b.textContent ?? '').includes('Read'),
        );
        readTabBtn.click();
        window.__flush();
        await new Promise((r) => setTimeout(r, 50));
        window.__flush();
      })()
    `);

    // 1. Save date stays disabled when draft equals saved date.
    const initialState = await session.evaluate<{
      type: string;
      value: string;
      placeholder: string;
      saveDisabled: boolean;
    }>(`
      (() => {
        const input = document.getElementById('read-date-301');
        input.focus();
        window.__flush();
        const saveBtn = document.querySelector('button[aria-label="Save completion date for Station Eleven"]');
        return {
          type: input.type,
          value: input.value,
          placeholder: input.placeholder,
          saveDisabled: saveBtn.disabled,
        };
      })()
    `);
    expect(initialState).toEqual({
      type: "text",
      value: "2026-10-01",
      placeholder: "YYYY, YYYY-MM, or YYYY-MM-DD",
      saveDisabled: true,
    });

    // Partial-date coordination (#478): imported YYYY-MM renders "Jun 2024" in America/Los_Angeles
    // without shifting to May 31, 2024, pre-fills "2024-06" in the text input, and keeps Save date disabled while untouched.
    const partialDateState = await session.evaluate<{
      inputValue: string;
      saveDisabled: boolean;
      hasClearBtn: boolean;
      renderedReadDate: string;
    }>(`
      (() => {
        const input = document.getElementById('read-date-303');
        const saveBtn = document.querySelector('button[aria-label="Save completion date for The Tombs of Atuan"]');
        const clearBtn = document.querySelector('button[aria-label="Clear completion date for The Tombs of Atuan"]');
        const summary = document.querySelector('summary[aria-label="Reading details for The Tombs of Atuan by Ursula K. Le Guin"]');
        const details = summary.closest('details');
        if (!details.open) {
          summary.click();
          window.__flush();
        }
        const rows = [...details.querySelectorAll('dl > div')];
        const readDateRow = rows.find((row) =>
          (row.querySelector('dt')?.textContent ?? '').trim() === 'Read date',
        );
        return {
          inputValue: input.value,
          saveDisabled: saveBtn.disabled,
          hasClearBtn: Boolean(clearBtn),
          renderedReadDate: (readDateRow?.querySelector('dd')?.textContent ?? '').trim(),
        };
      })()
    `);
    expect(partialDateState).toEqual({
      inputValue: "2024-06",
      saveDisabled: true,
      hasClearBtn: true,
      renderedReadDate: "Jun 2024",
    });

    // 2. Incomplete date string enables Save date, announces validation error, and sends zero PUT requests;
    // saving 2026-11-27 before local midnight in America/Los_Angeles (23:55 PST) is rejected as a future date.
    const invalidAndFutureBeforeMidnight = await session.evaluate<{
      incompleteDraft: string;
      saveDisabledBeforeClick: boolean;
      invalidPutCount: number;
      invalidAlertText: string;
      futurePutCount: number;
      futureAlertText: string;
    }>(`
      (() => {
        const input = document.getElementById('read-date-301');
        input.value = '2026-10-0';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        window.__flush();
        const saveBtn = document.querySelector('button[aria-label="Save completion date for Station Eleven"]');
        const saveDisabledBeforeClick = saveBtn.disabled;
        saveBtn.click();
        window.__flush();
        const invalidAlertText = (document.querySelector('[role="alert"]')?.textContent ?? '').trim();
        const invalidPutCount = window.__putCalls.length;

        input.value = '2026-11-27';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        window.__flush();
        saveBtn.click();
        window.__flush();
        const futureAlertText = (document.querySelector('[role="alert"]')?.textContent ?? '').trim();
        const futurePutCount = window.__putCalls.length;

        input.value = '2026-10-01';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        window.__flush();

        return {
          incompleteDraft: '2026-10-0',
          saveDisabledBeforeClick,
          invalidPutCount,
          invalidAlertText,
          futurePutCount,
          futureAlertText,
        };
      })()
    `);
    expect(invalidAndFutureBeforeMidnight.saveDisabledBeforeClick).toBe(false);
    expect(invalidAndFutureBeforeMidnight.invalidPutCount).toBe(0);
    expect(invalidAndFutureBeforeMidnight.invalidAlertText).toContain(
      "Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).",
    );
    expect(invalidAndFutureBeforeMidnight.futurePutCount).toBe(0);
    expect(invalidAndFutureBeforeMidnight.futureAlertText).toContain(
      "Completion date cannot be in the future.",
    );

    // 3. Saving 2026-11-26 renders "Nov 26, 2026" in Reading details under America/Los_Angeles, America/New_York, and UTC.
    await session.evaluate(`
      (async () => {
        const input = document.getElementById('read-date-302');
        input.value = '2026-11-26';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        window.__flush();
        const saveBtn = document.querySelector('button[aria-label="Save completion date for Piranesi"]');
        saveBtn.click();
        await new Promise((r) => setTimeout(r, 50));
        window.__flush();
      })()
    `);

    for (const tz of ["America/Los_Angeles", "America/New_York", "UTC"]) {
      await session.send("Emulation.setTimezoneOverride", { timezoneId: tz });
      const renderedReadDate = await session.evaluate<string>(`
        (() => {
          // Toggle Reading details closed and open in the active timezone so formatHistoryDate runs under tz
          const summary = document.querySelector('summary[aria-label="Reading details for Piranesi by Susanna Clarke"]');
          const details = summary.closest('details');
          if (details.open) {
            summary.click();
            window.__flush();
          }
          summary.click();
          window.__flush();
          const rows = [...details.querySelectorAll('dl > div')];
          const readDateRow = rows.find((row) =>
            (row.querySelector('dt')?.textContent ?? '').trim() === 'Read date',
          );
          return (readDateRow?.querySelector('dd')?.textContent ?? '').trim();
        })()
      `);
      expect(renderedReadDate).toBe("Nov 26, 2026");
    }

    // Restore America/Los_Angeles and verify Recent reads in Settings reordered Piranesi (2026-11-26) ahead of Station Eleven (2026-10-01).
    await session.send("Emulation.setTimezoneOverride", {
      timezoneId: "America/Los_Angeles",
    });
    const recentTitlesAfterSave = await session.evaluate<string[]>(`
      (async () => {
        const settingsBtn = [...document.querySelectorAll('header nav button')].find((b) =>
          (b.textContent ?? '').includes('Settings'),
        );
        settingsBtn.click();
        window.__flush();
        let recentHeading = null;
        for (let i = 0; i < 40; i++) {
          recentHeading = [...document.querySelectorAll('h2')].find((h) =>
            (h.textContent ?? '').trim() === 'Recent reads',
          );
          if (recentHeading) break;
          await new Promise((r) => setTimeout(r, 15));
          window.__flush();
        }
        const section = recentHeading.closest('section');
        return [...section.querySelectorAll('span.font-medium')].map((el) =>
          (el.textContent ?? '').trim(),
        );
      })()
    `);
    expect(recentTitlesAfterSave.slice(0, 2)).toEqual([
      "Piranesi",
      "Station Eleven",
    ]);

    // 4. Advance clock past local midnight in America/Los_Angeles (2026-11-27 00:10 PST = 2026-11-27T08:10:00Z),
    // verify 2026-11-27 is now accepted with caller timezone, and verify Mark Read renders partial-capable text input.
    const afterMidnightState = await session.evaluate<{
      savedDateAfterMidnight: string;
      lastPutBody: { read_at: string | null; timezone?: string } | null;
      markReadInputType: string;
      markReadPlaceholder: string;
    }>(`
      (async () => {
        window.__setFakeNow('2026-11-27T08:10:00Z');
        const viewHistoryBtn = [...document.querySelectorAll('button')].find((b) =>
          (b.textContent ?? '').includes('View full history'),
        );
        viewHistoryBtn.click();
        window.__flush();
        let historyInput = null;
        for (let i = 0; i < 40; i++) {
          historyInput = document.getElementById('read-date-302');
          if (historyInput) break;
          await new Promise((r) => setTimeout(r, 15));
          window.__flush();
        }
        historyInput.dispatchEvent(new FocusEvent('focus'));
        historyInput.value = '2026-11-27';
        historyInput.dispatchEvent(new Event('input', { bubbles: true }));
        window.__flush();
        const saveBtn = document.querySelector('button[aria-label="Save completion date for Piranesi"]');
        saveBtn.click();
        await new Promise((r) => setTimeout(r, 50));
        window.__flush();
        const lastPutBody = window.__putCalls.at(-1)?.body ?? null;

        const discoverBtn = [...document.querySelectorAll('header nav button')].find((b) =>
          (b.textContent ?? '').includes('Discover'),
        );
        discoverBtn.click();
        window.__flush();
        const menuTrigger = document.querySelector('[data-read-menu-trigger="101"]');
        menuTrigger.click();
        window.__flush();
        const markReadBtn = document.querySelector(
          'button[aria-label="Mark Read: The Left Hand of Darkness by Ursula K. Le Guin"]',
        );
        markReadBtn.click();
        window.__flush();
        let markReadInput = null;
        for (let i = 0; i < 40; i++) {
          markReadInput = document.getElementById('mark-read-date');
          if (markReadInput) break;
          await new Promise((r) => setTimeout(r, 15));
          window.__flush();
        }
        return {
          savedDateAfterMidnight: historyInput.value,
          lastPutBody,
          markReadInputType: markReadInput.type,
          markReadPlaceholder: markReadInput.placeholder,
        };
      })()
    `);
    expect(afterMidnightState).toEqual({
      savedDateAfterMidnight: "2026-11-27",
      lastPutBody: {
        read_at: "2026-11-27",
        timezone: "America/Los_Angeles",
      },
      markReadInputType: "text",
      markReadPlaceholder: "YYYY, YYYY-MM, or YYYY-MM-DD",
    });

    // 5. Failed date save rolls back only read_at/source while preserving concurrent rating and algorithm_score updates.
    const rollbackState = await session.evaluate<{
      readDateText: string;
      scoreText: string;
      fiveStarChecked: string | null;
    }>(`
      (async () => {
        // Close Mark Read if open and navigate back to Read history
        const closeModalBtn =
          document.querySelector('button[aria-label="Close Mark Read dialog"]') ??
          [...document.querySelectorAll('button')].find((b) =>
            (b.textContent ?? '').trim() === 'Not yet',
          );
        if (closeModalBtn) {
          closeModalBtn.click();
          window.__flush();
        }
        const navBtn = [...document.querySelectorAll('header nav button')].find((b) =>
          (b.textContent ?? '').includes('History'),
        );
        navBtn.click();
        window.__flush();
        const readTabBtn = [...document.querySelectorAll('section[aria-label="History filters"] button')].find((b) =>
          (b.textContent ?? '').includes('Read'),
        );
        readTabBtn.click();
        window.__flush();
        for (let i = 0; i < 40; i++) {
          if (document.getElementById('read-date-301')) break;
          await new Promise((r) => setTimeout(r, 15));
          window.__flush();
        }

        // Start a deferred failing date save on Station Eleven (301)
        window.__nextPutMode = 'deferred-fail';
        const input = document.getElementById('read-date-301');
        input.value = '2026-11-20';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        window.__flush();
        const saveBtn = document.querySelector('button[aria-label="Save completion date for Station Eleven"]');
        saveBtn.click();
        window.__flush();

        // Concurrently update rating to 5 stars while date PUT is in flight
        const rate5Btn = document.querySelector('[data-rating-star="history-301-5"]');
        rate5Btn.click();
        await new Promise((r) => setTimeout(r, 30));
        window.__flush();

        // Fail the in-flight date PUT
        window.__rejectPendingPut();
        await new Promise((r) => setTimeout(r, 50));
        window.__flush();

        const summary = document.querySelector('summary[aria-label="Reading details for Station Eleven by Emily St. John Mandel"]');
        const details = summary.closest('details');
        if (!details.open) {
          summary.click();
          window.__flush();
        }
        const rows = [...details.querySelectorAll('dl > div')];
        const readDateRow = rows.find((row) =>
          (row.querySelector('dt')?.textContent ?? '').trim() === 'Read date',
        );
        const updatedRate5 = document.querySelector('[data-rating-star="history-301-5"]');
        return {
          readDateText: (readDateRow?.querySelector('dd')?.textContent ?? '').trim(),
          scoreText: details.textContent ?? '',
          fiveStarChecked: updatedRate5?.getAttribute('aria-checked') ?? null,
        };
      })()
    `);
    expect(rollbackState.readDateText).toBe("Oct 1, 2026");
    expect(rollbackState.fiveStarChecked).toBe("true");
    expect(rollbackState.scoreText).toContain("96.2 / 100");
  });
});
