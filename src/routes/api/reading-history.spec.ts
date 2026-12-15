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
import { DELETE, PUT } from "./reading-history/[id]/+server";

afterEach(() => vi.clearAllMocks());

describe("reading-history endpoints", () => {
  it("loads reading history items via GET on /api/reading-history and exposes no collection write route", async () => {
    expect("PUT" in collectionRoute).toBe(false);

    engineMock.mockResolvedValue([
      {
        id: 3,
        title: "Good Omens",
        author: "Terry Pratchett",
        additional_authors: "Neil Gaiman",
        isbn: "9780060853983",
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
          title: "Good Omens",
          author: "Terry Pratchett",
          additional_authors: "Neil Gaiman",
          isbn: "9780060853983",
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
      additional_authors: "Charlie Jane Anders",
      isbn: "9780441478125",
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
        additional_authors: "Charlie Jane Anders",
        isbn: "9780441478125",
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

  it("updates and clears personal reviews via PUT on /api/reading-history/[id] and rejects reviews over 10,000 characters", async () => {
    engineMock.mockResolvedValueOnce({
      id: 3,
      title: "Piranesi",
      author: "Susanna Clarke",
      rating: 5,
      read_at: "2024-11-18",
      source: "goodreads_csv",
      created_at: "2024-12-01T00:00:00Z",
      review: "Haunting, quiet labyrinth story.",
      job_id: null,
    });

    const saveResponse = await PUT({
      params: { id: "3" },
      request: new Request("http://bookward.test/api/reading-history/3", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ review: "  Haunting, quiet labyrinth story.  " }),
      }),
    } as never);

    expect(saveResponse.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/3", {
      method: "PUT",
      body: JSON.stringify({ review: "Haunting, quiet labyrinth story." }),
    });
    expect(await saveResponse.json()).toEqual({
      item: expect.objectContaining({
        id: 3,
        review: "Haunting, quiet labyrinth story.",
      }),
      job_id: null,
    });

    const tooLongResponse = await PUT({
      params: { id: "3" },
      request: new Request("http://bookward.test/api/reading-history/3", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ review: "x".repeat(10_001) }),
      }),
    } as never);
    expect(tooLongResponse.status).toBe(400);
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

  it("updates exclude_from_recommendations via PUT on /api/reading-history/[id] and rejects non-booleans", async () => {
    engineMock.mockResolvedValueOnce({
      id: 12,
      title: "Piranesi",
      author: "Susanna Clarke",
      rating: 5,
      read_at: "2025-01-10",
      source: "goodreads_csv",
      created_at: "2025-01-11T00:00:00Z",
      review: "Favorite",
      exclude_from_recommendations: true,
      job_id: "job-score-excl-1",
    });

    const response = await PUT({
      params: { id: "12" },
      request: new Request("http://bookward.test/api/reading-history/12", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ exclude_from_recommendations: true }),
      }),
    } as never);

    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/12", {
      method: "PUT",
      body: JSON.stringify({ exclude_from_recommendations: true }),
    });
    expect(await response.json()).toEqual({
      item: expect.objectContaining({
        id: 12,
        rating: 5,
        exclude_from_recommendations: true,
      }),
      job_id: "job-score-excl-1",
    });

    for (const invalidValue of ["true", 1, 0, null, {}]) {
      const bad = await PUT({
        params: { id: "12" },
        request: new Request("http://bookward.test/api/reading-history/12", {
          method: "PUT",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ exclude_from_recommendations: invalidValue }),
        }),
      } as never);
      expect(bad.status).toBe(400);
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

  it("deletes a single read entry via DELETE on /api/reading-history/[id] with default, body, or query target_status", async () => {
    expect("DELETE" in collectionRoute).toBe(false);

    engineMock.mockResolvedValueOnce({
      deleted_id: 21,
      id: 21,
      target_status: "discover",
      updated_candidate_ids: [101],
      restored_candidates: [{ id: 101, status: "recommended" }],
      still_suppressed_by_other_read: false,
      job_id: "job-score-del-1",
    });

    const defaultDelete = await DELETE({
      params: { id: "21" },
      request: new Request("http://bookward.test/api/reading-history/21", {
        method: "DELETE",
      }),
      url: new URL("http://bookward.test/api/reading-history/21"),
    } as never);

    expect(defaultDelete.status).toBe(200);
    expect(engineMock).toHaveBeenLastCalledWith("/api/reading-history/21", {
      method: "DELETE",
      body: JSON.stringify({ target_status: "discover" }),
    });
    expect(await defaultDelete.json()).toEqual({
      deleted_id: 21,
      id: 21,
      target_status: "discover",
      updated_candidate_ids: [101],
      restored_candidates: [{ id: 101, status: "recommended" }],
      still_suppressed_by_other_read: false,
      job_id: "job-score-del-1",
    });

    engineMock.mockResolvedValueOnce({
      deleted_id: 22,
      id: 22,
      target_status: "shortlist",
      updated_candidate_ids: [102],
      restored_candidates: [{ id: 102, status: "saved" }],
      still_suppressed_by_other_read: false,
      job_id: "job-score-del-2",
    });

    const shortlistDelete = await DELETE({
      params: { id: "22" },
      request: new Request("http://bookward.test/api/reading-history/22", {
        method: "DELETE",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ target_status: "shortlist" }),
      }),
      url: new URL("http://bookward.test/api/reading-history/22"),
    } as never);

    expect(shortlistDelete.status).toBe(200);
    expect(engineMock).toHaveBeenLastCalledWith("/api/reading-history/22", {
      method: "DELETE",
      body: JSON.stringify({ target_status: "shortlist" }),
    });
    expect(await shortlistDelete.json()).toEqual(
      expect.objectContaining({
        deleted_id: 22,
        target_status: "shortlist",
        restored_candidates: [{ id: 102, status: "saved" }],
      }),
    );

    engineMock.mockResolvedValueOnce({
      deleted_id: 23,
      id: 23,
      target_status: "shortlist",
      updated_candidate_ids: [],
      restored_candidates: [],
      still_suppressed_by_other_read: true,
      job_id: "job-score-del-3",
    });

    const queryDelete = await DELETE({
      params: { id: "23" },
      request: new Request(
        "http://bookward.test/api/reading-history/23?target_status=shortlist",
        { method: "DELETE" },
      ),
      url: new URL(
        "http://bookward.test/api/reading-history/23?target_status=shortlist",
      ),
    } as never);

    expect(queryDelete.status).toBe(200);
    expect(await queryDelete.json()).toEqual(
      expect.objectContaining({
        deleted_id: 23,
        still_suppressed_by_other_read: true,
      }),
    );
  });

  it("validates DELETE IDs, target_status inputs, and 404 upstream errors on /api/reading-history/[id]", async () => {
    for (const badId of ["0", "-7", "abc", "4.5"]) {
      const res = await DELETE({
        params: { id: badId },
        request: new Request(`http://bookward.test/api/reading-history/${badId}`, {
          method: "DELETE",
        }),
        url: new URL(`http://bookward.test/api/reading-history/${badId}`),
      } as never);
      expect(res.status).toBe(400);
    }

    for (const badBody of [
      "not-json",
      JSON.stringify(["discover"]),
      JSON.stringify({ target_status: "read" }),
      JSON.stringify({ target_status: "" }),
      JSON.stringify({ target_status: null }),
    ]) {
      const res = await DELETE({
        params: { id: "10" },
        request: new Request("http://bookward.test/api/reading-history/10", {
          method: "DELETE",
          headers: { "content-type": "application/json" },
          body: badBody,
        }),
        url: new URL("http://bookward.test/api/reading-history/10"),
      } as never);
      expect(res.status).toBe(400);
    }

    const conflictRes = await DELETE({
      params: { id: "10" },
      request: new Request(
        "http://bookward.test/api/reading-history/10?target_status=discover",
        {
          method: "DELETE",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ target_status: "shortlist" }),
        },
      ),
      url: new URL(
        "http://bookward.test/api/reading-history/10?target_status=discover",
      ),
    } as never);
    expect(conflictRes.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();

    engineMock.mockRejectedValueOnce(new EngineError("Read entry not found", 404));
    const missingRes = await DELETE({
      params: { id: "404" },
      request: new Request("http://bookward.test/api/reading-history/404", {
        method: "DELETE",
      }),
      url: new URL("http://bookward.test/api/reading-history/404"),
    } as never);
    expect(missingRes.status).toBe(404);
    expect(await missingRes.json()).toEqual({ message: "Read entry not found" });
  });
});

describe("+page.svelte shared date session & Recent reads synchronization (Chromium CDP)", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "virtual-page-dates-entry.ts",
      files: {
        "virtual-page-dates-entry.ts": `
          import { mount, flushSync } from 'svelte';
          import ReaderPage from './src/routes/+page.svelte';

          const RealDate = Date;
          let fakeNowMs = RealDate.parse('2026-11-28T18:00:00Z');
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

          const fillerItems = Array.from({ length: 10 }, (_, idx) => {
            const num = 303 + idx;
            const day = String(20 - idx).padStart(2, '0');
            return {
              id: num,
              title: 'Archive Book ' + num,
              author: 'Archive Author ' + num,
              additional_authors: num === 303 ? 'Neil Gaiman' : '',
              isbn: num === 303 ? '9780060853983' : null,
              rating: num === 303 ? 0.25 : num === 304 ? null : 4,
              read_at: '2025-03-' + day,
              source: 'goodreads_csv',
              created_at: '2025-03-' + day + 'T12:00:00Z',
              rank_score: 75,
              algorithm_score: null,
              algorithm_explanation: [],
              metadata_confidence: 0.9,
            };
          });

          // 13 total items: data.history holds only the top 12 (301..312), while 313 sits outside
          // the initial overview slice until promoted by a completion-date edit.
          const rawReadingItems = [
            {
              id: 301,
              title: 'Station Eleven',
              author: 'Emily St. John Mandel',
              rating: 4,
              read_at: '2026-10-01',
              source: 'manual',
              created_at: '2026-10-01T12:00:00Z',
              rank_score: 92,
              algorithm_score: null,
              algorithm_explanation: [],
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
              algorithm_score: null,
              algorithm_explanation: [],
              metadata_confidence: 0.9,
            },
            ...fillerItems,
            {
              id: 313,
              title: 'The Dispossessed',
              author: 'Ursula K. Le Guin',
              rating: 3,
              read_at: '2020-01-15',
              source: 'manual_history',
              created_at: '2020-01-15T12:00:00Z',
              rank_score: 80,
              algorithm_score: null,
              algorithm_explanation: [],
              metadata_confidence: 0.92,
            },
          ];
          const readingItems = rawReadingItems.map((entry) => ({
            ...entry,
            completions: [
              {
                id: entry.id * 10,
                read_id: entry.id,
                read_at: entry.read_at,
                rating: entry.rating,
                review: '',
                source: entry.source,
                created_at: entry.created_at,
              },
            ],
          }));

          // @ts-ignore
          window.__scorePhase = 'initial';
          // @ts-ignore
          window.__scoreFetchCount = 0;
          // @ts-ignore
          window.__datePutMode = 'immediate';
          // @ts-ignore
          window.__resolvePendingDatePut = null;
          // @ts-ignore
          window.__rejectPendingDatePut = null;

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
              // @ts-ignore
              window.__scoreFetchCount = (window.__scoreFetchCount ?? 0) + 1;
              // @ts-ignore
              const refreshed = window.__scorePhase === 'refreshed';
              const requestedIds = (parsed.searchParams.get('ids') ?? '')
                .split(',')
                .map((raw) => Number(raw))
                .filter((n) => Number.isFinite(n) && n > 0);
              const scores = requestedIds.map((id) => {
                if (id === 301) {
                  return {
                    id: 301,
                    algorithm_score: refreshed ? 96.2 : 88.5,
                    algorithm_explanation: [refreshed ? 'Refreshed Station score' : 'Initial Station score'],
                    metadata_confidence: 0.95,
                  };
                }
                if (id === 313) {
                  return {
                    id: 313,
                    algorithm_score: refreshed ? 94.6 : 84.0,
                    algorithm_explanation: [refreshed ? 'Refreshed Dispossessed score' : 'Initial Dispossessed score'],
                    metadata_confidence: 0.92,
                  };
                }
                return {
                  id,
                  algorithm_score: 79.0,
                  algorithm_explanation: ['Baseline score'],
                  metadata_confidence: 0.9,
                };
              });
              return new Response(JSON.stringify({ scores }), {
                status: 200,
                headers: { 'content-type': 'application/json' },
              });
            }
            if (parsed.pathname.startsWith('/api/reading-history/') && method === 'PUT') {
              const pathParts = parsed.pathname.split('/').filter(Boolean);
              const isCompletionPut =
                pathParts.length === 5 && pathParts[3] === 'completions';
              const id = isCompletionPut
                ? Number(pathParts[2])
                : Number(pathParts[pathParts.length - 1]);
              const completionId = isCompletionPut ? Number(pathParts[4]) : null;
              const body = JSON.parse(String(init?.body ?? '{}'));
              const target = readingItems.find((entry) => entry.id === id);

              if (!isCompletionPut && 'rating' in body) {
                return new Response(
                  JSON.stringify({
                    item: { ...target, rating: body.rating },
                    job_id: null,
                  }),
                  { status: 200, headers: { 'content-type': 'application/json' } },
                );
              }

              const buildCommittedCompletionPayload = (snapshot) => {
                const nextSource = body.read_at === null ? 'manual_history' : 'manual';
                const updatedCompletion = {
                  id: completionId ?? snapshot.id * 10,
                  read_id: snapshot.id,
                  read_at: body.read_at ?? null,
                  rating: snapshot.rating,
                  review: body.review ?? '',
                  source: nextSource,
                  created_at: snapshot.created_at,
                };
                return {
                  completion: updatedCompletion,
                  item: {
                    ...snapshot,
                    read_at: body.read_at ?? null,
                    source: nextSource,
                    completions: [updatedCompletion],
                  },
                  job_id: null,
                };
              };

              // @ts-ignore
              if (window.__datePutMode === 'deferred-commit') {
                const preRatingSnapshot = { ...target };
                return await new Promise((resolve) => {
                  // @ts-ignore
                  window.__resolvePendingDatePut = () => {
                    // Intentionally return preRatingSnapshot.rating on the wire to verify
                    // date commits only patch { read_at, source } and never reset concurrent ratings.
                    resolve(
                      new Response(
                        JSON.stringify(buildCommittedCompletionPayload(preRatingSnapshot)),
                        { status: 200, headers: { 'content-type': 'application/json' } },
                      ),
                    );
                  };
                });
              }

              // @ts-ignore
              if (window.__datePutMode === 'deferred-fail') {
                return await new Promise((resolve) => {
                  // @ts-ignore
                  window.__rejectPendingDatePut = () => {
                    resolve(
                      new Response(JSON.stringify({ message: 'Simulated save failure' }), {
                        status: 500,
                        headers: { 'content-type': 'application/json' },
                      }),
                    );
                  };
                });
              }

              return new Response(
                JSON.stringify(buildCommittedCompletionPayload(target)),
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
            history: readingItems.slice(0, 12).map((r) => ({
              id: r.id,
              title: r.title,
              author: r.author,
              additional_authors: r.additional_authors ?? '',
              isbn: r.isbn ?? null,
              rating: r.rating,
              read_at: r.read_at,
            })),
            readCount: readingItems.length,
            hydrated: {
              discover: true,
              saved: true,
              decisions: true,
              history: true,
            },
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
            catalogQuality: {
              statuses: [{ quality_status: 'accepted', count: 1 }],
              identifiers: { total: 1, with_isbn13: 1, with_catalog_match: 1 },
              flags: {},
              version: 'v1',
              audit: { active: false, queued: 0, running: 0 },
            },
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

  it("promotes and reverts Recent Reads on completion-date edits without resetting concurrent rating or score updates", async () => {
    // 1. Open History -> Read so all 13 items and initial scores load.
    const initialHistoryScores = await session.evaluate<{
      score301: string;
      score313: string;
    }>(`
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
        for (let i = 0; i < 40; i++) {
          if (document.querySelector('[data-read-history-toggle="313"]')) break;
          await new Promise((r) => setTimeout(r, 15));
          window.__flush();
        }
        await new Promise((r) => setTimeout(r, 50));
        window.__flush();

        const openDetailsText = (label) => {
          const summary = document.querySelector(\`summary[aria-label="\${label}"]\`);
          const details = summary.closest('details');
          if (!details.open) {
            summary.click();
            window.__flush();
          }
          return details.textContent ?? '';
        };
        return {
          score301: openDetailsText('Reading details for Station Eleven by Emily St. John Mandel'),
          score313: openDetailsText('Reading details for The Dispossessed by Ursula K. Le Guin'),
        };
      })()
    `);
    expect(initialHistoryScores.score301).toContain("88.5 / 100");
    expect(initialHistoryScores.score313).toContain("84.0 / 100");

    // 2. Start an in-flight date edit on 313 (outside initial 12-item overview history),
    // concurrently update 313 and 301 to 5 stars, switch to Settings before the date PUT settles,
    // and verify Recent reads immediately promotes 313 with its 5-star rating.
    const inFlightRecentState = await session.evaluate<{
      recentTitles: string[];
      recentCount: number;
      recent313FiveStarChecked: string | null;
    }>(`
      (async () => {
        window.__scorePhase = 'refreshed';
        window.__datePutMode = 'deferred-commit';

        document.querySelector('[data-read-history-toggle="313"]').click();
        window.__flush();
        document.querySelector('[data-edit-completion="3130"]').click();
        window.__flush();
        const input313 = document.getElementById('edit-completion-date-313-3130');
        input313.value = '2026-11-26';
        input313.dispatchEvent(new Event('input', { bubbles: true }));
        window.__flush();
        const saveBtn313 = document.querySelector('[data-save-edit-completion="3130"]');
        saveBtn313.click();
        window.__flush();

        // Concurrently update ratings while 313's date PUT is still in flight.
        document.querySelector('[data-rating-star="history-313-5"]').click();
        document.querySelector('[data-rating-star="history-301-5"]').click();
        await new Promise((r) => setTimeout(r, 30));
        window.__flush();

        // Switch to Settings (unmounting ReadingHistoryPanel while 313's date PUT is still pending).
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
        const recentTitles = [...section.querySelectorAll('span.font-medium')].map((el) =>
          (el.textContent ?? '').trim(),
        );
        const recent313FiveStar = section.querySelector('[data-rating-star="recent-313-5"]');
        return {
          recentTitles,
          recentCount: recentTitles.length,
          recent313FiveStarChecked: recent313FiveStar?.getAttribute('aria-checked') ?? null,
        };
      })()
    `);
    expect(inFlightRecentState.recentCount).toBe(12);
    expect(inFlightRecentState.recentTitles.slice(0, 3)).toEqual([
      "The Dispossessed",
      "Station Eleven",
      "Piranesi",
    ]);
    expect(inFlightRecentState.recent313FiveStarChecked).toBe("true");

    // 3. Resolve 313's date PUT while on Settings (wire payload carries stale rating: 3).
    // Recent reads keeps 313 promoted at #1 with 5 stars, and remounting Read history preserves
    // both 5-star ratings and refreshed Bookward scores.
    const committedCrossViewState = await session.evaluate<{
      recentTitlesAfterCommit: string[];
      recent313FiveStarAfterCommit: string | null;
      readDate313: string;
      history313FiveStar: string | null;
      history301FiveStar: string | null;
      details313Text: string;
      details301Text: string;
    }>(`
      (async () => {
        window.__resolvePendingDatePut();
        await new Promise((r) => setTimeout(r, 50));
        window.__flush();

        const recentHeading = [...document.querySelectorAll('h2')].find((h) =>
          (h.textContent ?? '').trim() === 'Recent reads',
        );
        const section = recentHeading.closest('section');
        const recentTitlesAfterCommit = [...section.querySelectorAll('span.font-medium')].map((el) =>
          (el.textContent ?? '').trim(),
        );
        const recent313FiveStarAfterCommit =
          section.querySelector('[data-rating-star="recent-313-5"]')?.getAttribute('aria-checked') ?? null;

        const viewHistoryBtn = document.getElementById('recent-reads-view-history');
        viewHistoryBtn.click();
        window.__flush();
        for (let i = 0; i < 40; i++) {
          if (document.querySelector('[data-read-history-toggle="313"]')) break;
          await new Promise((r) => setTimeout(r, 15));
          window.__flush();
        }
        await new Promise((r) => setTimeout(r, 50));
        window.__flush();

        const getDetails = (label) => {
          const summary = document.querySelector(\`summary[aria-label="\${label}"]\`);
          const details = summary.closest('details');
          if (!details.open) {
            summary.click();
            window.__flush();
          }
          return details;
        };
        const details313 = getDetails('Reading details for The Dispossessed by Ursula K. Le Guin');
        const details301 = getDetails('Reading details for Station Eleven by Emily St. John Mandel');
        const readDateRow313 = [...details313.querySelectorAll('dl > div')].find(
          (row) => (row.querySelector('dt')?.textContent ?? '').trim() === 'Read date',
        );

        return {
          recentTitlesAfterCommit,
          recent313FiveStarAfterCommit,
          readDate313: (readDateRow313?.querySelector('dd')?.textContent ?? '').trim(),
          history313FiveStar:
            document.querySelector('[data-rating-star="history-313-5"]')?.getAttribute('aria-checked') ?? null,
          history301FiveStar:
            document.querySelector('[data-rating-star="history-301-5"]')?.getAttribute('aria-checked') ?? null,
          details313Text: details313.textContent ?? '',
          details301Text: details301.textContent ?? '',
        };
      })()
    `);
    expect(committedCrossViewState.recentTitlesAfterCommit.slice(0, 3)).toEqual([
      "The Dispossessed",
      "Station Eleven",
      "Piranesi",
    ]);
    expect(committedCrossViewState.recent313FiveStarAfterCommit).toBe("true");
    expect(committedCrossViewState.readDate313).toBe("Nov 26, 2026");
    expect(committedCrossViewState.history313FiveStar).toBe("true");
    expect(committedCrossViewState.history301FiveStar).toBe("true");
    expect(committedCrossViewState.details313Text).toContain("94.6 / 100");
    expect(committedCrossViewState.details301Text).toContain("96.2 / 100");

    // 4. Start a failing date edit on 301 (2026-10-01 -> 2026-11-27), concurrently update 301 to 4 stars,
    // fail the date PUT with 500, and verify 301's date and Recent reads order roll back without resetting
    // 301's concurrent 4-star rating or 96.2 / 100 score.
    const rollbackState = await session.evaluate<{
      readDate301: string;
      scoreText301: string;
      fourStarChecked301: string | null;
      recentTitlesAfterRollback: string[];
      recentFourStarChecked301: string | null;
    }>(`
      (async () => {
        window.__datePutMode = 'deferred-fail';
        document.querySelector('[data-read-history-toggle="301"]').click();
        window.__flush();
        document.querySelector('[data-edit-completion="3010"]').click();
        window.__flush();
        const input301 = document.getElementById('edit-completion-date-301-3010');
        input301.value = '2026-11-27';
        input301.dispatchEvent(new Event('input', { bubbles: true }));
        window.__flush();
        const saveBtn301 = document.querySelector('[data-save-edit-completion="3010"]');
        saveBtn301.click();
        window.__flush();

        // Concurrently change rating to 4 stars while date PUT is in flight.
        document.querySelector('[data-rating-star="history-301-4"]').click();
        await new Promise((r) => setTimeout(r, 30));
        window.__flush();

        // Fail the in-flight date PUT.
        window.__rejectPendingDatePut();
        await new Promise((r) => setTimeout(r, 50));
        window.__flush();

        const summary301 = document.querySelector('summary[aria-label="Reading details for Station Eleven by Emily St. John Mandel"]');
        const details301 = summary301.closest('details');
        if (!details301.open) {
          summary301.click();
          window.__flush();
        }
        const readDateRow301 = [...details301.querySelectorAll('dl > div')].find(
          (row) => (row.querySelector('dt')?.textContent ?? '').trim() === 'Read date',
        );
        const readDate301 = (readDateRow301?.querySelector('dd')?.textContent ?? '').trim();
        const scoreText301 = details301.textContent ?? '';
        const fourStarChecked301 =
          document.querySelector('[data-rating-star="history-301-4"]')?.getAttribute('aria-checked') ?? null;

        const settingsBtn = [...document.querySelectorAll('header nav button')].find((b) =>
          (b.textContent ?? '').includes('Settings'),
        );
        settingsBtn.click();
        window.__flush();
        await new Promise((r) => setTimeout(r, 30));
        window.__flush();

        const recentHeading = [...document.querySelectorAll('h2')].find((h) =>
          (h.textContent ?? '').trim() === 'Recent reads',
        );
        const section = recentHeading.closest('section');
        const recentTitlesAfterRollback = [...section.querySelectorAll('span.font-medium')].map((el) =>
          (el.textContent ?? '').trim(),
        );
        const recentFourStarChecked301 =
          section.querySelector('[data-rating-star="recent-301-4"]')?.getAttribute('aria-checked') ?? null;

        return {
          readDate301,
          scoreText301,
          fourStarChecked301,
          recentTitlesAfterRollback,
          recentFourStarChecked301,
        };
      })()
    `);
    expect(rollbackState.readDate301).toBe("Oct 1, 2026");
    expect(rollbackState.fourStarChecked301).toBe("true");
    expect(rollbackState.scoreText301).toContain("96.2 / 100");
    expect(rollbackState.recentTitlesAfterRollback.slice(0, 3)).toEqual([
      "The Dispossessed",
      "Station Eleven",
      "Piranesi",
    ]);
    expect(rollbackState.recentFourStarChecked301).toBe("true");
  });

  it("renders multi-author contributors and ISBN details, matches co-author/ISBN/source search, and sorts by Lowest rating and Author A–Z without extra score requests", async () => {
    const uiCheck = await session.evaluate<{
      recentByline303: string;
      historyCardByline303: string;
      isbnRow303: string | null;
      isbnRow302: string | null;
      coauthorMatches: string[];
      isbn10Matches: string[];
      sourceLabelMatches: string[];
      lowestRatingTitles: string[];
      authorSortFirst: string;
      authorSortLast: string;
      scoreFetchesDelta: number;
      bylineAfterRate303: string;
      isbnAfterRate303: string | null;
    }>(`
      (async () => {
        // Ensure we start on Settings to inspect Recent reads contributor rendering.
        const settingsBtn = [...document.querySelectorAll('header nav button')].find((b) =>
          (b.textContent ?? '').includes('Settings'),
        );
        settingsBtn.click();
        window.__flush();
        await new Promise((r) => setTimeout(r, 30));
        window.__flush();

        const recentHeading = [...document.querySelectorAll('h2')].find((h) =>
          (h.textContent ?? '').trim() === 'Recent reads',
        );
        const recentSection = recentHeading.closest('section');
        const recentCard303 = [...recentSection.querySelectorAll('span.font-medium')]
          .find((el) => (el.textContent ?? '').trim() === 'Archive Book 303')
          ?.parentElement;
        const recentByline303 = (recentCard303?.querySelector('small')?.textContent ?? '').trim();

        // Navigate to Reading History
        document.getElementById('recent-reads-view-history').click();
        window.__flush();
        for (let i = 0; i < 40; i++) {
          if (document.querySelector('[data-read-history-toggle="303"]')) break;
          await new Promise((r) => setTimeout(r, 15));
          window.__flush();
        }
        await new Promise((r) => setTimeout(r, 40));
        window.__flush();

        const getVisibleCardTitles = () =>
          [...document.querySelectorAll('article.card h2')].map((el) => (el.textContent ?? '').trim());

        const card303 = [...document.querySelectorAll('article.card')].find(
          (card) => (card.querySelector('h2')?.textContent ?? '').trim() === 'Archive Book 303',
        );
        const historyCardByline303 = (card303?.querySelector('h2 + p')?.textContent ?? '').trim();

        const openDetailsAndReadIsbn = (label) => {
          const summary = document.querySelector(\`summary[aria-label="\${label}"]\`);
          const details = summary.closest('details');
          if (!details.open) {
            summary.click();
            window.__flush();
          }
          const isbnRow = [...details.querySelectorAll('dl > div')].find(
            (row) => (row.querySelector('dt')?.textContent ?? '').trim() === 'ISBN',
          );
          return isbnRow ? (isbnRow.querySelector('dd')?.textContent ?? '').trim() : null;
        };

        const isbnRow303 = openDetailsAndReadIsbn(
          'Reading details for Archive Book 303 by Archive Author 303, Neil Gaiman',
        );
        const isbnRow302 = openDetailsAndReadIsbn(
          'Reading details for Piranesi by Susanna Clarke',
        );

        const scoreFetchesBefore = window.__scoreFetchCount ?? 0;

        const searchInput = document.querySelector('input[aria-label="Search reading history"]');
        const setSearch = (val) => {
          searchInput.value = val;
          searchInput.dispatchEvent(new Event('input', { bubbles: true }));
          window.__flush();
        };

        setSearch('Neil Gaiman');
        const coauthorMatches = getVisibleCardTitles();

        setSearch('0-06-085398-0');
        const isbn10Matches = getVisibleCardTitles();

        setSearch('Added in Bookward');
        const sourceLabelMatches = getVisibleCardTitles();

        setSearch('');

        const sortSelect = [...document.querySelectorAll('select')].find((sel) =>
          [...sel.options].some((opt) => opt.value === 'rating_low'),
        );
        sortSelect.value = 'rating_low';
        sortSelect.dispatchEvent(new Event('change', { bubbles: true }));
        window.__flush();
        const lowestRatingTitles = getVisibleCardTitles();

        sortSelect.value = 'author';
        sortSelect.dispatchEvent(new Event('change', { bubbles: true }));
        window.__flush();
        const authorSortedTitles = getVisibleCardTitles();

        const scoreFetchesDelta = (window.__scoreFetchCount ?? 0) - scoreFetchesBefore;

        // Inline rating edit on 303 preserves contributor byline and ISBN without page refresh
        document.querySelector('[data-rating-star="history-303-5"]').click();
        await new Promise((r) => setTimeout(r, 40));
        window.__flush();

        const updatedCard303 = [...document.querySelectorAll('article.card')].find(
          (card) => (card.querySelector('h2')?.textContent ?? '').trim() === 'Archive Book 303',
        );
        const bylineAfterRate303 = (updatedCard303?.querySelector('h2 + p')?.textContent ?? '').trim();
        const isbnAfterRate303 = openDetailsAndReadIsbn(
          'Reading details for Archive Book 303 by Archive Author 303, Neil Gaiman',
        );

        return {
          recentByline303,
          historyCardByline303,
          isbnRow303,
          isbnRow302,
          coauthorMatches,
          isbn10Matches,
          sourceLabelMatches,
          lowestRatingTitles,
          authorSortFirst: authorSortedTitles[0] ?? '',
          authorSortLast: authorSortedTitles[authorSortedTitles.length - 1] ?? '',
          scoreFetchesDelta,
          bylineAfterRate303,
          isbnAfterRate303,
        };
      })()
    `);

    expect(uiCheck.recentByline303).toBe("Archive Author 303, Neil Gaiman");
    expect(uiCheck.historyCardByline303).toBe("Archive Author 303, Neil Gaiman");
    expect(uiCheck.isbnRow303).toBe("9780060853983");
    expect(uiCheck.isbnRow302).toBeNull();
    expect(uiCheck.coauthorMatches).toEqual(["Archive Book 303"]);
    expect(uiCheck.isbn10Matches).toEqual(["Archive Book 303"]);
    expect(uiCheck.sourceLabelMatches).toEqual([
      "The Dispossessed",
      "Station Eleven",
      "Piranesi",
    ]);
    expect(uiCheck.lowestRatingTitles[0]).toBe("Archive Book 303");
    expect(uiCheck.lowestRatingTitles[uiCheck.lowestRatingTitles.length - 1]).toBe(
      "Archive Book 304",
    );
    expect(uiCheck.authorSortFirst).toBe("Archive Book 303");
    expect(uiCheck.authorSortLast).toBe("The Dispossessed");
    expect(uiCheck.scoreFetchesDelta).toBe(0);
    expect(uiCheck.bylineAfterRate303).toBe("Archive Author 303, Neil Gaiman");
    expect(uiCheck.isbnAfterRate303).toBe("9780060853983");
  });
});
