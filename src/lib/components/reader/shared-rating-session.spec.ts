import { afterEach, describe, expect, it, vi } from "vitest";
import type { BookCopy } from "#lib/book-copies.js";
import { rewriteShelfLocationPrefix } from "#lib/shelf-acquisition.js";
import {
  getOrCreateReadingHistoryCacheEntry,
  getSharedDateSession,
  getSharedExclusionSession,
  getSharedRatingSession,
  getSharedReviewSession,
  patchCachedReadingHistoryBulk,
  removeCachedReadingHistoryItem,
  renameCachedReadingHistoryShelfLocation,
  subscribeCachedReadingHistoryItems,
} from "./shared-rating-session.js";
import type { ReadingHistoryItem } from "./types.js";

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function makeHistoryItem(
  overrides: Partial<ReadingHistoryItem> & { id: number; title: string },
): ReadingHistoryItem {
  return {
    author: "Susanna Clarke",
    source: "manual",
    rating: null,
    read_at: "2026-08-01",
    created_at: "2026-08-01T00:00:00Z",
    page_count: null,
    genres: [],
    rank_score: null,
    algorithm_score: null,
    algorithm_explanation: [],
    metadata_confidence: null,
    ...overrides,
  };
}

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json" },
  });
}

describe("shared reading-history sessions", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("reuses WeakMap instances per sessionKey without colliding across rating and date surfaces", () => {
    const keyA = {};
    const keyB = {};

    const ratingA1 = getSharedRatingSession(keyA);
    const ratingA2 = getSharedRatingSession(keyA);
    const ratingB = getSharedRatingSession(keyB);

    const dateA1 = getSharedDateSession(keyA);
    const dateA2 = getSharedDateSession(keyA);
    const dateB = getSharedDateSession(keyB);

    expect(ratingA1).toBe(ratingA2);
    expect(ratingA1).not.toBe(ratingB);
    expect(dateA1).toBe(dateA2);
    expect(dateA1).not.toBe(dateB);
    expect(ratingA1 as unknown).not.toBe(dateA1 as unknown);
    expect("notifyItemRemoved" in ratingA1).toBe(true);
    expect("notifyItemRemoved" in dateA1).toBe(false);
  });

  it("pins active cache keys via onStateChange across mid-flight cache switches and cleans up after completion", async () => {
    const sessionKey = {};
    const cacheKeyA = {};
    const cacheKeyB = {};

    const entryA = getOrCreateReadingHistoryCacheEntry(cacheKeyA);
    entryA.items = [
      makeHistoryItem({
        id: 10,
        title: "Piranesi",
        rating: 3,
        read_at: "2026-07-01",
        source: "goodreads",
      }),
    ];
    entryA.state = "ready";
    entryA.isPanelMounted = false;

    const entryB = getOrCreateReadingHistoryCacheEntry(cacheKeyB);
    entryB.items = [
      makeHistoryItem({
        id: 10,
        title: "Piranesi",
        rating: 3,
        read_at: "2026-07-01",
        source: "goodreads",
      }),
    ];
    entryB.state = "ready";
    entryB.isPanelMounted = false;

    const ratingFetch = deferred<Response>();
    const dateFetch = deferred<Response>();
    const fetchCalls: Array<{ url: string; init?: RequestInit }> = [];

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        fetchCalls.push({ url, init });
        const parsed = JSON.parse(String(init?.body ?? "{}")) as Record<
          string,
          unknown
        >;
        if ("rating" in parsed) {
          return ratingFetch.promise;
        }
        return dateFetch.promise;
      }),
    );

    let activeCacheKey: object = cacheKeyA;
    const ratingStates: Array<{
      overrides: Record<number, number | null>;
      pending: number[];
    }> = [];
    const dateStates: Array<{
      overrides: Record<number, { read_at: string | null; source?: string }>;
      pending: number[];
    }> = [];

    const ratingSession = getSharedRatingSession(sessionKey);
    const dateSession = getSharedDateSession(sessionKey);

    const unsubRatingState = ratingSession.subscribeState(
      ({ overrides, pendingIds }) => {
        ratingStates.push({ overrides: { ...overrides }, pending: [...pendingIds] });
      },
    );
    const unsubDateState = dateSession.subscribeState(
      ({ overrides, pendingIds }) => {
        dateStates.push({ overrides: { ...overrides }, pending: [...pendingIds] });
      },
    );

    ratingSession.setHandlers({
      getProfileHeaders: () => ({ "x-bookward-profile": "prof-1" }),
      getCacheKey: () => activeCacheKey,
      announceSuccess: vi.fn(),
      announceError: vi.fn(),
    });
    dateSession.setHandlers({
      getProfileHeaders: () => ({ "x-bookward-profile": "prof-1" }),
      getCacheKey: () => activeCacheKey,
      getBrowserTimeZone: () => "America/Los_Angeles",
      refreshLocalToday: () => "2026-08-15",
      announceSuccess: vi.fn(),
      announceError: vi.fn(),
    });

    const ratingPromise = ratingSession.controller.update(
      { id: 10, title: "Piranesi", rating: 3 },
      4.5,
    );
    const datePromise = dateSession.controller.update(
      { id: 10, title: "Piranesi", read_at: "2026-07-01", source: "goodreads" },
      "2026-08-10",
    );

    // Optimistic writes apply to cacheKeyA while in-flight
    expect(entryA.items[0]?.rating).toBe(4.5);
    expect(entryA.items[0]?.read_at).toBe("2026-08-10");
    expect(entryB.items[0]?.rating).toBe(3);
    expect(entryB.items[0]?.read_at).toBe("2026-07-01");
    expect([...ratingSession.getPendingIds()]).toEqual([10]);
    expect([...dateSession.getPendingIds()]).toEqual([10]);

    // Switch active cache key mid-flight before PUT responses resolve
    activeCacheKey = cacheKeyB;

    ratingFetch.resolve(
      jsonResponse(200, {
        item: { id: 10, rating: 4.5, source: "manual" },
        job_id: "job-r1",
      }),
    );
    dateFetch.resolve(
      jsonResponse(200, {
        item: { id: 10, read_at: "2026-08-10", source: "manual" },
        job_id: "job-d1",
      }),
    );

    await Promise.all([ratingPromise, datePromise]);

    // Pinned cacheKeyA receives committed source & needsScoreRefresh; cacheKeyB stays untouched
    expect(entryA.items[0]).toMatchObject({
      id: 10,
      rating: 4.5,
      read_at: "2026-08-10",
      source: "manual",
    });
    expect(entryA.needsScoreRefresh).toBe(true);
    expect(entryB.items[0]).toMatchObject({
      id: 10,
      rating: 3,
      read_at: "2026-07-01",
      source: "goodreads",
    });
    expect(entryB.needsScoreRefresh).toBe(false);

    // Once pendingIds drain, activeCacheKeys is cleared so subsequent edits target cacheKeyB
    vi.stubGlobal(
      "fetch",
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        const parsed = JSON.parse(String(init?.body ?? "{}")) as Record<
          string,
          unknown
        >;
        return jsonResponse(200, {
          item: {
            id: 10,
            ...("rating" in parsed ? { rating: parsed.rating } : {}),
            ...("read_at" in parsed ? { read_at: parsed.read_at } : {}),
          },
        });
      }),
    );

    await ratingSession.controller.update(
      { id: 10, title: "Piranesi", rating: 4.5 },
      5,
    );
    await dateSession.controller.update(
      { id: 10, title: "Piranesi", read_at: "2026-08-10", source: "manual" },
      "2026-08-12",
    );

    expect(entryB.items[0]).toMatchObject({
      id: 10,
      rating: 5,
      read_at: "2026-08-12",
    });
    expect(entryB.needsScoreRefresh).toBe(true);
    expect(fetchCalls).toHaveLength(2);
    expect(ratingStates[0]).toEqual({ overrides: {}, pending: [] });
    expect(dateStates[0]).toEqual({ overrides: {}, pending: [] });

    unsubRatingState();
    unsubDateState();
  });

  it("shares fenced PUT mutation flow, score queuing, and subscriber fan-out on success", async () => {
    const sessionKey = {};
    const cacheKey = {};
    const cacheSnapshots: ReadingHistoryItem[][] = [];
    const unsubscribeCache = subscribeCachedReadingHistoryItems(
      cacheKey,
      (items) => {
        cacheSnapshots.push(items);
      },
    );
    const cacheEntry = getOrCreateReadingHistoryCacheEntry(cacheKey);
    cacheEntry.items = [
      makeHistoryItem({
        id: 21,
        title: "Station Eleven",
        rating: null,
        read_at: "2026-06-01",
        source: "goodreads",
      }),
    ];
    cacheEntry.state = "ready";

    const events: string[] = [];
    const requests: Array<{
      url: string;
      headers: Record<string, string>;
      body: Record<string, unknown>;
    }> = [];

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<
          string,
          unknown
        >;
        events.push(`fetch:${"rating" in body ? "rating" : "date"}`);
        requests.push({
          url: String(input),
          headers: (init?.headers ?? {}) as Record<string, string>,
          body,
        });
        if ("rating" in body) {
          return jsonResponse(200, {
            item: { id: 21, rating: 4, source: "manual" },
            job_id: "job-101",
          });
        }
        return jsonResponse(200, {
          item: { id: 21, read_at: "2026-06-15", source: "manual_history" },
          job_id: "job-102",
        });
      }),
    );

    const ratingSession = getSharedRatingSession(sessionKey);
    const dateSession = getSharedDateSession(sessionKey);

    ratingSession.subscribeItemRating((id, rating) => {
      events.push(`itemRating:${id}:${String(rating)}`);
    });
    ratingSession.subscribeItemSource((id, source) => {
      events.push(`itemSource:${id}:${source}`);
    });
    ratingSession.subscribeScoreRefresh(() => {
      events.push("ratingScoreRefresh");
    });

    dateSession.subscribeItemDate((id, patch) => {
      events.push(`itemDate:${id}:${String(patch.read_at)}:${patch.source ?? ""}`);
    });
    dateSession.subscribeCommitted((res) => {
      events.push(`dateCommitted:${res.id}:${String(res.read_at)}:${res.source ?? ""}`);
    });
    dateSession.subscribeScoreRefresh(() => {
      events.push("dateScoreRefresh");
    });

    let seqCounter = 40;
    const beginScoreMutation = vi.fn((actionKey: string) => {
      const seq = ++seqCounter;
      events.push(`begin:${actionKey}:${seq}`);
      return {
        seq,
        finish: () => {
          events.push(`finish:${actionKey}:${seq}`);
        },
      };
    });
    const onScoreJobQueued = vi.fn(
      (actionKey: string, payload: unknown, trackedSeq?: number) => {
        const jobId = (payload as { job_id?: string }).job_id ?? "";
        events.push(`queued:${actionKey}:${jobId}:${String(trackedSeq)}`);
      },
    );

    ratingSession.setHandlers({
      getProfileHeaders: () => ({ "x-bookward-profile": "reader-a" }),
      getCacheKey: () => cacheKey,
      announceSuccess: (msg) => events.push(`ratingSuccess:${msg}`),
      announceError: (msg) => events.push(`ratingError:${msg}`),
      onItemRated: (id, r) => events.push(`onItemRated:${id}:${String(r)}`),
      beginScoreMutation,
      onScoreJobQueued,
    });

    dateSession.setHandlers({
      getProfileHeaders: () => ({ "x-bookward-profile": "reader-a" }),
      getCacheKey: () => cacheKey,
      getBrowserTimeZone: () => {
        events.push("getBrowserTimeZone");
        return "Europe/Berlin";
      },
      refreshLocalToday: () => {
        events.push("refreshLocalToday");
        return "2026-08-20";
      },
      announceSuccess: (msg) => events.push(`dateSuccess:${msg}`),
      announceError: (msg) => events.push(`dateError:${msg}`),
      onItemDateChanged: (id, p) =>
        events.push(`onItemDateChanged:${id}:${String(p.read_at)}`),
      beginScoreMutation,
      onScoreJobQueued,
    });

    await ratingSession.controller.update(
      { id: 21, title: "Station Eleven", rating: null },
      4,
    );
    await dateSession.controller.update(
      { id: 21, title: "Station Eleven", read_at: "2026-06-01", source: "manual" },
      "2026-06-15",
    );

    expect(requests).toEqual([
      {
        url: "/api/reading-history/21",
        headers: {
          "content-type": "application/json",
          "x-bookward-profile": "reader-a",
        },
        body: { rating: 4 },
      },
      {
        url: "/api/reading-history/21",
        headers: {
          "content-type": "application/json",
          "x-bookward-profile": "reader-a",
        },
        body: { read_at: "2026-06-15", timezone: "Europe/Berlin" },
      },
    ]);

    expect(events).toEqual([
      "onItemRated:21:4",
      "itemRating:21:4",
      "begin:history-rating:41",
      "fetch:rating",
      "queued:history-rating:job-101:41",
      "finish:history-rating:41",
      "onItemRated:21:4",
      "itemRating:21:4",
      "itemSource:21:manual",
      'ratingSuccess:Rated "Station Eleven" 4 stars.',
      "ratingScoreRefresh",
      "onItemDateChanged:21:2026-06-15",
      "itemDate:21:2026-06-15:manual",
      "begin:history-date:42",
      "refreshLocalToday",
      "getBrowserTimeZone",
      "fetch:date",
      "queued:history-date:job-102:42",
      "finish:history-date:42",
      "onItemDateChanged:21:2026-06-15",
      "itemDate:21:2026-06-15:manual_history",
      "dateCommitted:21:2026-06-15:manual_history",
      'dateSuccess:Updated completion date for "Station Eleven" to 2026-06-15.',
      "dateScoreRefresh",
    ]);

    expect(cacheSnapshots.length).toBeGreaterThan(1);
    unsubscribeCache();
  });

  it("notifies score-refresh subscribers and marks cache only on server-mutated rollbacks while surfacing parsed errors", async () => {
    const sessionKey = {};
    const cacheKey = {};
    const cacheEntry = getOrCreateReadingHistoryCacheEntry(cacheKey);
    cacheEntry.items = [
      makeHistoryItem({
        id: 30,
        title: "Jonathan Strange & Mr Norrell",
        rating: 2,
        read_at: "2026-05-01",
        source: "goodreads",
      }),
    ];
    cacheEntry.state = "ready";

    const ratingErrors: string[] = [];
    const dateErrors: string[] = [];
    const ratingSources: Array<{ id: number; source: string }> = [];
    let ratingScoreRefreshes = 0;
    let dateScoreRefreshes = 0;
    let finishedFences = 0;

    const ratingSession = getSharedRatingSession(sessionKey);
    const dateSession = getSharedDateSession(sessionKey);

    ratingSession.subscribeScoreRefresh(() => {
      ratingScoreRefreshes += 1;
    });
    ratingSession.subscribeItemSource((id, source) => {
      ratingSources.push({ id, source });
    });
    dateSession.subscribeScoreRefresh(() => {
      dateScoreRefreshes += 1;
    });

    ratingSession.setHandlers({
      getProfileHeaders: () => ({}),
      getCacheKey: () => cacheKey,
      announceSuccess: vi.fn(),
      announceError: (msg) => ratingErrors.push(msg),
      beginScoreMutation: () => ({
        seq: 1,
        finish: () => {
          finishedFences += 1;
        },
      }),
    });
    dateSession.setHandlers({
      getProfileHeaders: () => ({}),
      getCacheKey: () => cacheKey,
      getBrowserTimeZone: () => "UTC",
      refreshLocalToday: () => "2026-08-20",
      announceSuccess: vi.fn(),
      announceError: (msg) => dateErrors.push(msg),
      beginScoreMutation: () => ({
        seq: 2,
        finish: () => {
          finishedFences += 1;
        },
      }),
    });

    // 1. Immediate PUT failures (serverMutatedBeforeFailure === false) do NOT trigger score refresh
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("not json", { status: 500 })),
    );

    await ratingSession.controller.update(
      { id: 30, title: "Jonathan Strange & Mr Norrell", rating: 2 },
      5,
    );
    await dateSession.controller.update(
      {
        id: 30,
        title: "Jonathan Strange & Mr Norrell",
        read_at: "2026-05-01",
        source: "goodreads",
      },
      "2026-05-10",
    );

    expect(ratingErrors).toEqual([
      "Rating could not be saved. Your change was reverted.",
    ]);
		expect(dateErrors).toEqual([
			'Completion date for "Jonathan Strange & Mr Norrell" could not be saved. Your change was reverted.'
		]);
    expect(ratingScoreRefreshes).toBe(0);
    expect(dateScoreRefreshes).toBe(0);
    expect(cacheEntry.needsScoreRefresh).toBe(false);
    expect(finishedFences).toBe(2);

    // 2. First PUT succeeds on server, queued follow-up PUT fails (serverMutatedBeforeFailure === true)
    const firstRatingPut = deferred<Response>();
    const secondRatingPut = deferred<Response>();
    const firstDatePut = deferred<Response>();
    const secondDatePut = deferred<Response>();
    let ratingCalls = 0;
    let dateCalls = 0;

    vi.stubGlobal(
      "fetch",
      vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<
          string,
          unknown
        >;
        if ("rating" in body) {
          ratingCalls += 1;
          return ratingCalls === 1
            ? firstRatingPut.promise
            : secondRatingPut.promise;
        }
        dateCalls += 1;
        return dateCalls === 1 ? firstDatePut.promise : secondDatePut.promise;
      }),
    );

    const r1 = ratingSession.controller.update(
      { id: 30, title: "Jonathan Strange & Mr Norrell", rating: 2 },
      4,
    );
    const r2 = ratingSession.controller.update(
      { id: 30, title: "Jonathan Strange & Mr Norrell", rating: 2 },
      5,
    );

    firstRatingPut.resolve(
      jsonResponse(200, {
        item: { id: 30, rating: 4, source: "manual" },
      }),
    );
    await Promise.resolve();
    await Promise.resolve();
    secondRatingPut.resolve(
      jsonResponse(409, { detail: "Profile restore in progress." }),
    );
    await Promise.all([r1, r2]);

    expect(ratingScoreRefreshes).toBe(1);
    expect(ratingSources).toEqual([{ id: 30, source: "manual" }]);
    expect(cacheEntry.items[0]?.source).toBe("manual");
    expect(cacheEntry.items[0]?.rating).toBe(4);
    expect(cacheEntry.needsScoreRefresh).toBe(true);
    expect(ratingErrors).toEqual([
      "Rating could not be saved. Your change was reverted.",
      "Profile restore in progress.",
    ]);

    cacheEntry.needsScoreRefresh = false;

    const d1 = dateSession.controller.update(
      {
        id: 30,
        title: "Jonathan Strange & Mr Norrell",
        read_at: "2026-05-01",
        source: "manual",
      },
      "2026-05-05",
    );
    const d2 = dateSession.controller.update(
      {
        id: 30,
        title: "Jonathan Strange & Mr Norrell",
        read_at: "2026-05-01",
        source: "manual",
      },
      "2026-05-09",
    );

    firstDatePut.resolve(
      jsonResponse(200, {
        item: { id: 30, read_at: "2026-05-05", source: "manual" },
      }),
    );
    await Promise.resolve();
    await Promise.resolve();
    secondDatePut.resolve(
      jsonResponse(422, { message: "Date cannot be in the future." }),
    );
    await Promise.all([d1, d2]);

    expect(dateScoreRefreshes).toBe(1);
    expect(cacheEntry.items[0]?.read_at).toBe("2026-05-05");
    expect(cacheEntry.needsScoreRefresh).toBe(true);
    expect(dateErrors).toEqual([
			'Completion date for "Jonathan Strange & Mr Norrell" could not be saved. Your change was reverted.',
			'Completion date for "Jonathan Strange & Mr Norrell" could not be saved: Date cannot be in the future.',
    ]);
    expect(finishedFences).toBe(6);
  });

  it("preserves per-surface initial reconciliation and notifyItemRemoved hooks", async () => {
    const sessionKey = {};
    const cacheKey = {};
    const cacheEntry = getOrCreateReadingHistoryCacheEntry(cacheKey);
    cacheEntry.items = [
      makeHistoryItem({ id: 50, title: "The Left Hand of Darkness", rating: 3 }),
      makeHistoryItem({ id: 51, title: "The Dispossessed", rating: 4 }),
    ];
    cacheEntry.state = "ready";

    vi.stubGlobal(
      "fetch",
      vi.fn(async (_input: RequestInfo | URL, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<
          string,
          unknown
        >;
        return jsonResponse(200, {
          item: {
            id: 50,
            ...("rating" in body ? { rating: body.rating } : {}),
            ...("read_at" in body ? { read_at: body.read_at } : {}),
          },
        });
      }),
    );

    const ratingSession = getSharedRatingSession(sessionKey);
    const dateSession = getSharedDateSession(sessionKey);

    await ratingSession.controller.update(
      { id: 50, title: "The Left Hand of Darkness", rating: 3 },
      5,
    );
    await dateSession.controller.update(
      {
        id: 50,
        title: "The Left Hand of Darkness",
        read_at: "2026-08-01",
        source: "manual",
      },
      "2026-08-03",
    );

    expect(ratingSession.getOverrides()).toEqual({ 50: 5 });
    expect(dateSession.getOverrides()).toEqual({
      50: { read_at: "2026-08-03", source: "manual" },
    });

    // First history snapshot: rating reconciles immediately; date skips initial snapshot (hasInitializedHistoryRef)
    const snapshot1 = [{ id: 50 }];
    ratingSession.reconcileHistoryIfChanged(snapshot1);
    dateSession.reconcileHistoryIfChanged(snapshot1);

    expect(ratingSession.getOverrides()).toEqual({});
    expect(dateSession.getOverrides()).toEqual({
      50: { read_at: "2026-08-03", source: "manual" },
    });

    // Same snapshot reference is a no-op on both surfaces
    await ratingSession.controller.update(
      { id: 50, title: "The Left Hand of Darkness", rating: 3 },
      4,
    );
    ratingSession.reconcileHistoryIfChanged(snapshot1);
    dateSession.reconcileHistoryIfChanged(snapshot1);
    expect(ratingSession.getOverrides()).toEqual({ 50: 4 });
    expect(dateSession.getOverrides()).toEqual({
      50: { read_at: "2026-08-03", source: "manual" },
    });

    // Second distinct snapshot reference reconciles both surfaces
    const snapshot2 = [{ id: 50 }];
    ratingSession.reconcileHistoryIfChanged(snapshot2);
    dateSession.reconcileHistoryIfChanged(snapshot2);
    expect(ratingSession.getOverrides()).toEqual({});
    expect(dateSession.getOverrides()).toEqual({});

    // notifyItemRemoved evicts rating override, notifies state listeners only when override existed, and notifies removal subscribers
    await ratingSession.controller.update(
      { id: 50, title: "The Left Hand of Darkness", rating: 3 },
      5,
    );

    const stateNotifications: Array<Record<number, number | null>> = [];
    const removedIds: number[] = [];
    const unsubState = ratingSession.subscribeState(({ overrides }) => {
      stateNotifications.push({ ...overrides });
    });
    const unsubRemoved = ratingSession.subscribeItemRemoved((id) => {
      removedIds.push(id);
    });
    stateNotifications.length = 0;

    removeCachedReadingHistoryItem(cacheKey, 50);
    ratingSession.notifyItemRemoved(50);

    expect(ratingSession.getOverrides()).toEqual({});
    expect(stateNotifications).toEqual([{}]);
    expect(removedIds).toEqual([50]);
    expect(cacheEntry.items.map((item) => item.id)).toEqual([51]);
    expect(cacheEntry.needsScoreRefresh).toBe(true);

    // Removing an ID without an override still notifies itemRemoved listeners without redundant state emission
    ratingSession.notifyItemRemoved(999);
    expect(stateNotifications).toEqual([{}]);
    expect(removedIds).toEqual([50, 999]);

    unsubState();
    unsubRemoved();
  });

  it("isolates shared review session state per cacheKey, preserves drafts on error/clear, and announces only for the active cacheKey", async () => {
    const sessionKey = {};
    const cacheKeyA = {};
    const cacheKeyB = {};

    const entryA = getOrCreateReadingHistoryCacheEntry(cacheKeyA);
    entryA.items = [
      makeHistoryItem({
        id: 12,
        title: "Piranesi",
        review: "Initial A",
      }),
    ];
    entryA.state = "ready";

    const entryB = getOrCreateReadingHistoryCacheEntry(cacheKeyB);
    entryB.items = [
      makeHistoryItem({
        id: 12,
        title: "The Dispossessed",
        review: "Initial B",
      }),
    ];
    entryB.state = "ready";

    const fetchA = deferred<Response>();
    const fetchB = deferred<Response>();
    let fetchCount = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(() => {
        fetchCount += 1;
        return fetchCount === 1 ? fetchA.promise : fetchB.promise;
      }),
    );

    const reviewSession = getSharedReviewSession(sessionKey);
    expect(getSharedReviewSession(sessionKey)).toBe(reviewSession);

    let activeCacheKey: object = cacheKeyA;
    const announcements: string[] = [];
    reviewSession.setHandlers({
      getProfileHeaders: () => ({ "x-bookward-profile": "prof-a" }),
      getCacheKey: () => activeCacheKey,
      announceSuccess: (msg) => announcements.push(`success:${msg}`),
      announceError: (msg) => announcements.push(`error:${msg}`),
    });

    reviewSession.setDraft(cacheKeyA, 12, "Updated A");
    const saveA = reviewSession.saveReview({
      cacheKey: cacheKeyA,
      id: 12,
      title: "Piranesi",
      review: "Updated A",
    });

    expect(reviewSession.getState(cacheKeyA).pendingIds.has(12)).toBe(true);
    expect(reviewSession.getState(cacheKeyB).pendingIds.has(12)).toBe(false);

    // Switch active profile to B while A is in flight, then start a clear on B
    activeCacheKey = cacheKeyB;
    const clearB = reviewSession.saveReview({
      cacheKey: cacheKeyB,
      id: 12,
      title: "The Dispossessed",
      review: "",
      draft: "",
    });
    expect(reviewSession.getState(cacheKeyB).drafts[12]).toBe("");
    expect(reviewSession.getState(cacheKeyB).pendingIds.has(12)).toBe(true);

    // Resolve stale Profile A save: patches cacheKeyA, clears A's draft & pending, does not announce or touch B
    fetchA.resolve(
      jsonResponse(200, { item: { id: 12, review: "Updated A", source: "manual" } }),
    );
    await saveA;

    expect(entryA.items[0]?.review).toBe("Updated A");
    expect(reviewSession.getState(cacheKeyA).drafts).toEqual({});
    expect(reviewSession.getState(cacheKeyA).pendingIds.size).toBe(0);
    expect(entryB.items[0]?.review).toBe("Initial B");
    expect(reviewSession.getState(cacheKeyB).pendingIds.has(12)).toBe(true);
    expect(announcements).toEqual([]);

    // Reject active Profile B clear: announces error, preserves empty draft, records error, clears pending
    fetchB.resolve(jsonResponse(500, { message: "Review save failed." }));
    await clearB;

    expect(entryB.items[0]?.review).toBe("Initial B");
    expect(reviewSession.getState(cacheKeyB).drafts[12]).toBe("");
    expect(reviewSession.getState(cacheKeyB).errors[12]).toBe("Review save failed.");
    expect(reviewSession.getState(cacheKeyB).pendingIds.size).toBe(0);
    expect(announcements).toEqual(["error:Review save failed."]);

    // evictItem removes draft, error, and pending state for deleted item
    reviewSession.evictItem(cacheKeyB, 12);
    expect(reviewSession.getState(cacheKeyB).drafts).toEqual({});
    expect(reviewSession.getState(cacheKeyB).errors).toEqual({});
  });

  it("isolates shared exclusion session per cacheKey, prevents duplicate requests, tracks rescore lifecycle across unmount, and rolls back errors", async () => {
    const sessionKey = {};
    const cacheKeyA = {};
    const cacheKeyB = {};

    const entryA = getOrCreateReadingHistoryCacheEntry(cacheKeyA);
    entryA.items = [
      makeHistoryItem({
        id: 14,
        title: "Piranesi",
        exclude_from_recommendations: false,
      }),
    ];
    entryA.state = "ready";
    entryA.isPanelMounted = false;

    const entryB = getOrCreateReadingHistoryCacheEntry(cacheKeyB);
    entryB.items = [
      makeHistoryItem({
        id: 14,
        title: "The Dispossessed",
        exclude_from_recommendations: false,
      }),
    ];
    entryB.state = "ready";
    entryB.isPanelMounted = true;

    const fetchA = deferred<Response>();
    const fetchB = deferred<Response>();
    const fetchCalls: Array<{ url: string; body: Record<string, unknown> }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<
          string,
          unknown
        >;
        fetchCalls.push({ url: String(input), body });
        return fetchCalls.length === 1 ? fetchA.promise : fetchB.promise;
      }),
    );

    const exclusionSession = getSharedExclusionSession(sessionKey);
    expect(getSharedExclusionSession(sessionKey)).toBe(exclusionSession);

    let activeCacheKey: object = cacheKeyA;
    const events: string[] = [];
    let seqCounter = 10;
    const unsubRefresh = exclusionSession.subscribeScoreRefresh(() => {
      events.push("scoreRefresh");
    });

    exclusionSession.setHandlers({
      getProfileHeaders: () => ({ "x-bookward-profile": "prof-a" }),
      getCacheKey: () => activeCacheKey,
      announceSuccess: (msg) => events.push(`success:${msg}`),
      announceError: (msg) => events.push(`error:${msg}`),
      beginScoreMutation: (actionKey) => {
        const seq = ++seqCounter;
        events.push(`begin:${actionKey}:${seq}`);
        return {
          seq,
          finish: () => events.push(`finish:${actionKey}:${seq}`),
        };
      },
      onScoreJobQueued: (actionKey, payload, trackedSeq) => {
        const jobId = (payload as { job_id?: string | null }).job_id ?? "";
        events.push(`queued:${actionKey}:${jobId}:${String(trackedSeq)}`);
      },
    });

    const toggleA = exclusionSession.toggleExclusion({
      cacheKey: cacheKeyA,
      id: 14,
      title: "Piranesi",
      previousExcluded: false,
    });

    // Optimistic cache update + duplicate request prevention while in flight
    expect(entryA.items[0]?.exclude_from_recommendations).toBe(true);
    expect(exclusionSession.getState(cacheKeyA).pendingIds.has(14)).toBe(true);
    expect(exclusionSession.getState(cacheKeyB).pendingIds.has(14)).toBe(false);
    const duplicate = await exclusionSession.toggleExclusion({
      cacheKey: cacheKeyA,
      id: 14,
      title: "Piranesi",
      previousExcluded: true,
    });
    expect(duplicate).toBe(false);
    expect(fetchCalls).toHaveLength(1);

    // Switch active cacheKey to B while A is still in flight
    activeCacheKey = cacheKeyB;
    const toggleB = exclusionSession.toggleExclusion({
      cacheKey: cacheKeyB,
      id: 14,
      title: "The Dispossessed",
      previousExcluded: false,
    });
    expect(entryB.items[0]?.exclude_from_recommendations).toBe(true);
    expect(exclusionSession.getState(cacheKeyB).pendingIds.has(14)).toBe(true);
    expect(fetchCalls).toHaveLength(2);

    // Resolve stale profile A: updates cacheA + flags needsScoreRefresh on unmounted A, but does NOT announce or emit scoreRefresh on B
    fetchA.resolve(
      jsonResponse(200, {
        item: {
          id: 14,
          exclude_from_recommendations: true,
          source: "manual",
        },
        job_id: "job-excl-a",
      }),
    );
    expect(await toggleA).toBe(true);

    expect(entryA.items[0]?.exclude_from_recommendations).toBe(true);
    expect(entryA.needsScoreRefresh).toBe(true);
    expect(exclusionSession.getState(cacheKeyA).pendingIds.size).toBe(0);
    expect(events).toEqual([
      "begin:reading-history-exclude-14:11",
      "begin:reading-history-exclude-14:12",
      "finish:reading-history-exclude-14:11",
    ]);

    // Reject active profile B: rolls back cacheB, stores error, announces error
    fetchB.resolve(
      jsonResponse(503, { message: "Engine temporarily unavailable." }),
    );
    expect(await toggleB).toBe(false);

    expect(entryB.items[0]?.exclude_from_recommendations).toBe(false);
    expect(exclusionSession.getState(cacheKeyB).errors[14]).toBe(
      "Engine temporarily unavailable.",
    );
    expect(exclusionSession.getState(cacheKeyB).pendingIds.size).toBe(0);
    expect(events).toEqual([
      "begin:reading-history-exclude-14:11",
      "begin:reading-history-exclude-14:12",
      "finish:reading-history-exclude-14:11",
      "error:Engine temporarily unavailable.",
      "finish:reading-history-exclude-14:12",
    ]);

    // Retry active profile B and succeed: fires onScoreJobQueued, scoreRefresh, and announceSuccess
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse(200, {
          item: {
            id: 14,
            exclude_from_recommendations: true,
            source: "manual",
          },
          job_id: "job-excl-b",
        }),
      ),
    );
    expect(
      await exclusionSession.toggleExclusion({
        cacheKey: cacheKeyB,
        id: 14,
        title: "The Dispossessed",
        previousExcluded: false,
      }),
    ).toBe(true);

    expect(entryB.items[0]?.exclude_from_recommendations).toBe(true);
    expect(exclusionSession.getState(cacheKeyB).errors).toEqual({});
    expect(events.slice(-5)).toEqual([
      "begin:reading-history-exclude-14:13",
      "queued:reading-history-exclude-14:job-excl-b:13",
      "scoreRefresh",
      "success:Excluded The Dispossessed from recommendations.",
      "finish:reading-history-exclude-14:13",
    ]);

    // evictItem clears errors and pendingIds
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => jsonResponse(500, { message: "Failed again." })),
    );
    await exclusionSession.toggleExclusion({
      cacheKey: cacheKeyB,
      id: 14,
      title: "The Dispossessed",
      previousExcluded: true,
    });
    expect(exclusionSession.getState(cacheKeyB).errors[14]).toBe("Failed again.");
    exclusionSession.evictItem(cacheKeyB, 14);
    expect(exclusionSession.getState(cacheKeyB).errors).toEqual({});

    unsubRefresh();
  });

  it("writes server-returned completions and reconciled fields into cache across rating, date, and review sessions", async () => {
    const sessionKey = {};
    const cacheKey = {};
    const entry = getOrCreateReadingHistoryCacheEntry(cacheKey);
    entry.items = [
      makeHistoryItem({
        id: 21,
        title: "Piranesi",
        rating: 5,
        read_at: "2026-02-14",
        review: "Newest review",
        source: "goodreads",
        completions: [
          {
            id: 202,
            read_id: 21,
            read_at: "2026-02-14",
            rating: 5,
            review: "Newest review",
            source: "goodreads",
            created_at: "2026-02-14T12:00:00Z",
          },
          {
            id: 201,
            read_id: 21,
            read_at: "2024-06-08",
            rating: 4,
            review: "Earlier review",
            source: "goodreads",
            created_at: "2024-06-08T12:00:00Z",
          },
        ],
      }),
    ];
    entry.state = "ready";

    const ratingSession = getSharedRatingSession(sessionKey);
    const dateSession = getSharedDateSession(sessionKey);
    const reviewSession = getSharedReviewSession(sessionKey);

    ratingSession.setHandlers({
      getProfileHeaders: () => ({}),
      getCacheKey: () => cacheKey,
      announceSuccess: vi.fn(),
      announceError: vi.fn(),
    });
    dateSession.setHandlers({
      getProfileHeaders: () => ({}),
      getCacheKey: () => cacheKey,
      getBrowserTimeZone: () => "UTC",
      refreshLocalToday: () => "2026-08-15",
      announceSuccess: vi.fn(),
      announceError: vi.fn(),
    });
    reviewSession.setHandlers({
      getProfileHeaders: () => ({}),
      getCacheKey: () => cacheKey,
      announceSuccess: vi.fn(),
      announceError: vi.fn(),
    });

    const committedPatches: Array<{ session: string; id: number; patch: unknown }> = [];
    const unsubRating = ratingSession.subscribeItemCommitted((id, patch) => {
      committedPatches.push({ session: "rating", id, patch });
    });
    const unsubDate = dateSession.subscribeItemCommitted((id, patch) => {
      committedPatches.push({ session: "date", id, patch });
    });
    const unsubReview = reviewSession.subscribeItemCommitted(cacheKey, (id, patch) => {
      committedPatches.push({ session: "review", id, patch });
    });

    // 1. Rating session commits updated completions
    const ratingCompletions = [
      {
        id: 202,
        read_id: 21,
        read_at: "2026-02-14",
        rating: 4.5,
        review: "Newest review",
        source: "manual",
        created_at: "2026-02-14T12:00:00Z",
      },
      {
        id: 201,
        read_id: 21,
        read_at: "2024-06-08",
        rating: 4,
        review: "Earlier review",
        source: "goodreads",
        created_at: "2024-06-08T12:00:00Z",
      },
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse(200, {
          item: {
            id: 21,
            rating: 4.5,
            read_at: "2026-02-14",
            review: "Newest review",
            source: "manual",
            completions: ratingCompletions,
          },
          job_id: "job-r-sync",
        }),
      ),
    );
    await ratingSession.controller.update(
      { id: 21, title: "Piranesi", rating: 5 },
      4.5,
    );
    expect(entry.items[0]?.rating).toBe(4.5);
    expect(entry.items[0]?.source).toBe("manual");
    expect(entry.items[0]?.completions).toEqual(ratingCompletions);

    // 2. Date session commits reordered completions and server-reconciled rating/review/read_at
    const reorderedCompletions = [
      {
        id: 201,
        read_id: 21,
        read_at: "2024-06-08",
        rating: 4,
        review: "Earlier review",
        source: "goodreads",
        created_at: "2024-06-08T12:00:00Z",
      },
      {
        id: 202,
        read_id: 21,
        read_at: "2022-01-19",
        rating: 4.5,
        review: "Newest review",
        source: "manual_history",
        created_at: "2026-02-14T12:00:00Z",
      },
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse(200, {
          item: {
            id: 21,
            rating: 4,
            read_at: "2024-06-08",
            review: "Earlier review",
            source: "manual_history",
            completions: reorderedCompletions,
          },
          job_id: "job-d-sync",
        }),
      ),
    );
    await dateSession.controller.update(
      { id: 21, title: "Piranesi", read_at: "2026-02-14", source: "manual" },
      "2022-01-19",
    );
    expect(entry.items[0]?.read_at).toBe("2024-06-08");
    expect(entry.items[0]?.rating).toBe(4);
    expect(entry.items[0]?.review).toBe("Earlier review");
    expect(entry.items[0]?.source).toBe("manual_history");
    expect(entry.items[0]?.completions).toEqual(reorderedCompletions);

    // 3. Review session commits updated completions and reconciled fields
    const reviewCompletions = [
      {
        id: 201,
        read_id: 21,
        read_at: "2024-06-08",
        rating: 4,
        review: "Updated personal review",
        source: "manual_history",
        created_at: "2024-06-08T12:00:00Z",
      },
      {
        id: 202,
        read_id: 21,
        read_at: "2022-01-19",
        rating: 4.5,
        review: "Newest review",
        source: "manual_history",
        created_at: "2026-02-14T12:00:00Z",
      },
    ];
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse(200, {
          item: {
            id: 21,
            rating: 4,
            read_at: "2024-06-08",
            review: "Updated personal review",
            source: "manual_history",
            completions: reviewCompletions,
          },
        }),
      ),
    );
    const savedReview = await reviewSession.saveReview({
      cacheKey,
      id: 21,
      title: "Piranesi",
      review: "Updated personal review",
    });
    expect(savedReview).toBe(true);
    expect(entry.items[0]?.review).toBe("Updated personal review");
    expect(entry.items[0]?.completions).toEqual(reviewCompletions);
    expect(committedPatches.map((c) => c.session)).toEqual([
      "rating",
      "date",
      "review",
    ]);

    unsubRating();
    unsubDate();
    unsubReview();
  });

  it("restores last committed completions and reconciled fields on partial-mutation rollback", async () => {
    const sessionKey = {};
    const cacheKey = {};
    const entry = getOrCreateReadingHistoryCacheEntry(cacheKey);
    entry.items = [
      makeHistoryItem({
        id: 22,
        title: "The Left Hand of Darkness",
        rating: 3,
        read_at: "2025-05-01",
        review: "Initial",
        source: "goodreads",
        completions: [
          {
            id: 301,
            read_id: 22,
            read_at: "2025-05-01",
            rating: 3,
            review: "Initial",
            source: "goodreads",
            created_at: "2025-05-01T12:00:00Z",
          },
        ],
      }),
    ];
    entry.state = "ready";

    const ratingSession = getSharedRatingSession(sessionKey);
    const dateSession = getSharedDateSession(sessionKey);
    ratingSession.setHandlers({
      getProfileHeaders: () => ({}),
      getCacheKey: () => cacheKey,
      announceSuccess: vi.fn(),
      announceError: vi.fn(),
    });
    dateSession.setHandlers({
      getProfileHeaders: () => ({}),
      getCacheKey: () => cacheKey,
      getBrowserTimeZone: () => "UTC",
      refreshLocalToday: () => "2026-08-15",
      announceSuccess: vi.fn(),
      announceError: vi.fn(),
    });

    // Rating partial-mutation rollback: first PUT succeeds, queued second PUT fails
    const r1Fetch = deferred<Response>();
    const r2Fetch = deferred<Response>();
    let rCalls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(() => {
        rCalls += 1;
        return rCalls === 1 ? r1Fetch.promise : r2Fetch.promise;
      }),
    );

    const r1 = ratingSession.controller.update(
      { id: 22, title: "The Left Hand of Darkness", rating: 3 },
      4,
    );
    const r2 = ratingSession.controller.update(
      { id: 22, title: "The Left Hand of Darkness", rating: 4 },
      5,
    );

    const r1Completions = [
      {
        id: 301,
        read_id: 22,
        read_at: "2025-05-01",
        rating: 4,
        review: "Initial",
        source: "manual",
        created_at: "2025-05-01T12:00:00Z",
      },
    ];
    r1Fetch.resolve(
      jsonResponse(200, {
        item: {
          id: 22,
          rating: 4,
          source: "manual",
          completions: r1Completions,
        },
        job_id: "job-r1",
      }),
    );
    r2Fetch.resolve(jsonResponse(500, { message: "Second rating failed." }));
    await Promise.all([r1, r2]);

    expect(entry.items[0]?.rating).toBe(4);
    expect(entry.items[0]?.source).toBe("manual");
    expect(entry.items[0]?.completions).toEqual(r1Completions);

    // Date partial-mutation rollback: first PUT succeeds, queued second PUT fails
    const d1Fetch = deferred<Response>();
    const d2Fetch = deferred<Response>();
    let dCalls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(() => {
        dCalls += 1;
        return dCalls === 1 ? d1Fetch.promise : d2Fetch.promise;
      }),
    );

    const d1 = dateSession.controller.update(
      { id: 22, title: "The Left Hand of Darkness", read_at: "2025-05-01", source: "manual" },
      "2026-01-10",
    );
    const d2 = dateSession.controller.update(
      { id: 22, title: "The Left Hand of Darkness", read_at: "2026-01-10", source: "manual" },
      "2026-02-10",
    );

    const d1Completions = [
      {
        id: 301,
        read_id: 22,
        read_at: "2026-01-10",
        rating: 4,
        review: "Initial",
        source: "manual_history",
        created_at: "2025-05-01T12:00:00Z",
      },
    ];
    d1Fetch.resolve(
      jsonResponse(200, {
        item: {
          id: 22,
          read_at: "2026-01-10",
          rating: 4,
          source: "manual_history",
          completions: d1Completions,
        },
        job_id: "job-d1",
      }),
    );
    d2Fetch.resolve(jsonResponse(500, { message: "Second date failed." }));
    await Promise.all([d1, d2]);

    expect(entry.items[0]?.read_at).toBe("2026-01-10");
    expect(entry.items[0]?.source).toBe("manual_history");
    expect(entry.items[0]?.completions).toEqual(d1Completions);
  });

  it("does not clobber unrelated cached fields when rating, review, or single-completion date wire payloads are stale", async () => {
    const sessionKey = {};
    const cacheKey = {};
    const entry = getOrCreateReadingHistoryCacheEntry(cacheKey);
    entry.items = [
      makeHistoryItem({
        id: 23,
        title: "The Dispossessed",
        rating: 3,
        read_at: "2026-11-26",
        review: "Current review",
        source: "goodreads",
        completions: [
          {
            id: 401,
            read_id: 23,
            read_at: "2026-11-26",
            rating: 3,
            review: "Current review",
            source: "goodreads",
            created_at: "2024-03-01T12:00:00Z",
          },
        ],
      }),
    ];
    entry.state = "ready";

    const ratingSession = getSharedRatingSession(sessionKey);
    const dateSession = getSharedDateSession(sessionKey);
    const reviewSession = getSharedReviewSession(sessionKey);
    ratingSession.setHandlers({
      getProfileHeaders: () => ({}),
      getCacheKey: () => cacheKey,
      announceSuccess: vi.fn(),
      announceError: vi.fn(),
    });
    dateSession.setHandlers({
      getProfileHeaders: () => ({}),
      getCacheKey: () => cacheKey,
      getBrowserTimeZone: () => "UTC",
      refreshLocalToday: () => "2026-12-01",
      announceSuccess: vi.fn(),
      announceError: vi.fn(),
    });
    reviewSession.setHandlers({
      getProfileHeaders: () => ({}),
      getCacheKey: () => cacheKey,
      announceSuccess: vi.fn(),
      announceError: vi.fn(),
    });

    // Rating commit with stale read_at/review must preserve optimistic read_at & review
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse(200, {
          item: {
            id: 23,
            rating: 5,
            read_at: "2024-03-01",
            review: "Stale review",
            source: "manual",
          },
          job_id: null,
        }),
      ),
    );
    await ratingSession.controller.update(
      { id: 23, title: "The Dispossessed", rating: 3 },
      5,
    );
    expect(entry.items[0]?.rating).toBe(5);
    expect(entry.items[0]?.read_at).toBe("2026-11-26");
    expect(entry.items[0]?.review).toBe("Current review");

    // Review commit with stale rating/read_at must preserve rating & read_at
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse(200, {
          item: {
            id: 23,
            rating: 3,
            read_at: "2024-03-01",
            review: "Fresh review",
            source: "manual",
          },
        }),
      ),
    );
    const saved = await reviewSession.saveReview({
      cacheKey,
      id: 23,
      title: "The Dispossessed",
      review: "Fresh review",
    });
    expect(saved).toBe(true);
    expect(entry.items[0]?.rating).toBe(5);
    expect(entry.items[0]?.read_at).toBe("2026-11-26");
    expect(entry.items[0]?.review).toBe("Fresh review");

    // Single-completion date commit with stale rating/review must preserve rating & review
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        jsonResponse(200, {
          item: {
            id: 23,
            rating: 3,
            read_at: "2026-11-27",
            review: "Stale review",
            source: "manual",
            completions: [
              {
                id: 401,
                read_id: 23,
                read_at: "2026-11-27",
                rating: 3,
                review: "Stale review",
                source: "manual",
                created_at: "2024-03-01T12:00:00Z",
              },
            ],
          },
          job_id: null,
        }),
      ),
    );
    await dateSession.controller.update(
      { id: 23, title: "The Dispossessed", read_at: "2026-11-26", source: "manual" },
      "2026-11-27",
    );
    expect(entry.items[0]?.read_at).toBe("2026-11-27");
    expect(entry.items[0]?.rating).toBe(5);
    expect(entry.items[0]?.review).toBe("Fresh review");
  });

  it("patches multiple reading history items in one pass and notifies subscribers once", () => {
    const cacheKey = {};
    const entry = getOrCreateReadingHistoryCacheEntry(cacheKey);
    const originalItems = [
      makeHistoryItem({
        id: 1,
        title: "Book A",
        tags: ["systems"],
        exclude_from_recommendations: false,
      }),
      makeHistoryItem({
        id: 2,
        title: "Book B",
        tags: ["systems", "old"],
        exclude_from_recommendations: false,
      }),
      makeHistoryItem({
        id: 3,
        title: "Book C",
        tags: ["fiction"],
        exclude_from_recommendations: false,
      }),
    ];
    entry.items = originalItems;
    entry.state = "ready";

    const notifications: ReadingHistoryItem[][] = [];
    const unsubscribe = subscribeCachedReadingHistoryItems(cacheKey, (items) => {
      notifications.push(items);
    });
    notifications.length = 0;

    const changed = patchCachedReadingHistoryBulk(cacheKey, [
      { id: 1, tags: ["systems", "technical"], exclude_from_recommendations: true },
      { id: 2, tags: ["systems", "technical"], exclude_from_recommendations: true },
    ]);
    expect(changed).toBe(true);
    expect(notifications).toHaveLength(1);
    expect(entry.items).not.toBe(originalItems);
    expect(entry.items[0]?.tags).toEqual(["systems", "technical"]);
    expect(entry.items[0]?.exclude_from_recommendations).toBe(true);
    expect(entry.items[1]?.tags).toEqual(["systems", "technical"]);
    expect(entry.items[1]?.exclude_from_recommendations).toBe(true);
    expect(entry.items[2]).toBe(originalItems[2]);

    // No-op patch does not copy or notify
    const refAfterFirst = entry.items;
    const secondChanged = patchCachedReadingHistoryBulk(cacheKey, [
      { id: 1, tags: ["systems", "technical"], exclude_from_recommendations: true },
    ]);
    expect(secondChanged).toBe(false);
    expect(entry.items).toBe(refAfterFirst);
    expect(notifications).toHaveLength(1);
    unsubscribe();
  });

  it("rewrites top-level and nested copy shelf locations, preserves untouched items, and notifies subscribers", () => {
    const makeCopy = (
      overrides: Partial<BookCopy> & { id: number; shelf_location: string | null },
    ): BookCopy => ({
      candidate_id: null,
      read_id: 1,
      is_primary: true,
      book_format: "print",
      isbn: null,
      ddc: null,
      lcc: null,
      call_number: null,
      acquisition_source: null,
      acquired_at: null,
      purchase_price: null,
      replacement_value: null,
      copy_condition: null,
      inventory_status: null,
      last_verified_at: null,
      disposition_status: null,
      deaccessioned_at: null,
      disposal_proceeds: null,
      note: "",
      created_at: "2026-08-01T00:00:00Z",
      updated_at: "2026-08-01T00:00:00Z",
      ...overrides,
    });

    const cacheKey = {};
    const entry = getOrCreateReadingHistoryCacheEntry(cacheKey);
    const matchingCopy = makeCopy({
      id: 101,
      read_id: 1,
      shelf_location: "Office > Sci-Fi > Favorites",
    });
    const untouchedCopy = makeCopy({
      id: 102,
      read_id: 1,
      is_primary: false,
      shelf_location: "Bedroom > Nightstand",
    });
    const copyOnlyMatch = makeCopy({
      id: 201,
      read_id: 2,
      shelf_location: "Office > Sci-Fi",
    });
    const originalItems = [
      makeHistoryItem({
        id: 1,
        title: "Book With Top-Level And Copy Match",
        shelf_location: "Office > Sci-Fi",
        copies: [matchingCopy, untouchedCopy],
      }),
      makeHistoryItem({
        id: 2,
        title: "Book With Nested Copy-Only Match",
        shelf_location: "Living Room > Shelf A",
        copies: [copyOnlyMatch],
      }),
      makeHistoryItem({
        id: 3,
        title: "Untouched Book With Empty Copies",
        shelf_location: "Bedroom > Shelf B",
        copies: [],
      }),
      makeHistoryItem({
        id: 4,
        title: "Untouched Book With Missing Copies",
        shelf_location: null,
      }),
    ];
    entry.items = originalItems;
    entry.state = "ready";

    const notifications: ReadingHistoryItem[][] = [];
    const unsubscribe = subscribeCachedReadingHistoryItems(cacheKey, (items) => {
      notifications.push(items);
    });
    notifications.length = 0;

    const rewriteDescendant = (current: string | null | undefined) => {
      const rewritten = rewriteShelfLocationPrefix(
        current,
        "Office > Sci-Fi",
        "Study > Speculative",
        true,
      );
      return rewritten.ok && rewritten.matched ? rewritten.value : current;
    };

    const changed = renameCachedReadingHistoryShelfLocation(
      cacheKey,
      rewriteDescendant,
    );
    expect(changed).toBe(true);
    expect(notifications).toHaveLength(1);
    expect(entry.items).not.toBe(originalItems);

    // Item 1: both top-level and matching copy updated; untouched copy preserved
    expect(entry.items[0]?.shelf_location).toBe("Study > Speculative");
    expect(entry.items[0]?.copies).not.toBe(originalItems[0]?.copies);
    expect(entry.items[0]?.copies?.[0]?.shelf_location).toBe(
      "Study > Speculative > Favorites",
    );
    expect(entry.items[0]?.copies?.[1]).toBe(untouchedCopy);

    // Item 2: top-level unchanged, nested copy updated, new copies array allocated
    expect(entry.items[1]?.shelf_location).toBe("Living Room > Shelf A");
    expect(entry.items[1]?.copies).not.toBe(originalItems[1]?.copies);
    expect(entry.items[1]?.copies?.[0]?.shelf_location).toBe("Study > Speculative");

    // Items 3 and 4: untouched by reference
    expect(entry.items[2]).toBe(originalItems[2]);
    expect(entry.items[3]).toBe(originalItems[3]);

    // Copy-only rename in a separate pass still notifies subscribers
    const itemsBeforeCopyOnly = entry.items;
    const copyOnlyChanged = renameCachedReadingHistoryShelfLocation(
      cacheKey,
      (current) => {
        const rewritten = rewriteShelfLocationPrefix(
          current,
          "Bedroom > Nightstand",
          "Bedroom > Top Shelf",
          false,
        );
        return rewritten.ok && rewritten.matched ? rewritten.value : current;
      },
    );
    expect(copyOnlyChanged).toBe(true);
    expect(notifications).toHaveLength(2);
    expect(entry.items).not.toBe(itemsBeforeCopyOnly);
    expect(entry.items[0]?.shelf_location).toBe("Study > Speculative");
    expect(entry.items[0]?.copies?.[1]?.shelf_location).toBe("Bedroom > Top Shelf");
    expect(entry.items[1]).toBe(itemsBeforeCopyOnly[1]);

    // Exact-match (includeDescendants = false) leaves descendant paths untouched and does not notify
    const itemsBeforeExactNoop = entry.items;
    const exactChanged = renameCachedReadingHistoryShelfLocation(
      cacheKey,
      (current) => {
        const rewritten = rewriteShelfLocationPrefix(
          current,
          "Study",
          "Library",
          false,
        );
        return rewritten.ok && rewritten.matched ? rewritten.value : current;
      },
    );
    expect(exactChanged).toBe(false);
    expect(entry.items).toBe(itemsBeforeExactNoop);
    expect(notifications).toHaveLength(2);

    unsubscribe();
  });
});
