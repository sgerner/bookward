import { afterEach, describe, expect, it, vi } from "vitest";
import {
  CATALOG_QUALITY_POLL_INTERVAL_MS,
  createCatalogQualityPoller,
  DEFAULT_CATALOG_QUALITY,
  normalizeCatalogQuality,
  type CatalogQuality,
} from "#lib/catalog-quality.js";
import { EngineError } from "#lib/server/engine.js";

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import * as qualityRoute from "./candidates/quality/+server";

afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe("GET /api/candidates/quality", () => {
  it("exposes GET only and normalizes upstream catalog quality payloads", async () => {
    expect("POST" in qualityRoute).toBe(false);
    expect("PUT" in qualityRoute).toBe(false);
    expect("DELETE" in qualityRoute).toBe(false);

    engineMock.mockResolvedValueOnce({
      statuses: [
        { quality_status: "accepted", count: 140 },
        { quality_status: "quarantine", count: 9 },
        { quality_status: "pending", count: 35 },
        { quality_status: 42, count: "bad" },
      ],
      identifiers: { total: 184, with_isbn13: 150, with_catalog_match: 140 },
      flags: { catalog_unmatched: 9, ignored_nan: Number.NaN },
      version: "candidate-quality-v4",
      audit: {
        status: "running",
        active: true,
        mode: "full",
        last_mode: "incremental",
        batch_size: 50,
        subbatch_size: 10,
        remaining: 35.8,
        progress: 1.4,
        started_at: "2026-11-28 21:00:00.000000",
        completed_at: "",
        job_id: "job-audit-99",
        last_error: "",
        can_retry: false,
      },
    });

    const response = await qualityRoute.GET({} as never);
    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/candidates/quality");
    expect(await response.json()).toEqual({
      statuses: [
        { quality_status: "accepted", count: 140 },
        { quality_status: "quarantine", count: 9 },
        { quality_status: "pending", count: 35 },
      ],
      identifiers: { total: 184, with_isbn13: 150, with_catalog_match: 140 },
      flags: { catalog_unmatched: 9 },
      version: "candidate-quality-v4",
      audit: {
        status: "running",
        active: true,
        mode: "full",
        last_mode: "incremental",
        batch_size: 50,
        subbatch_size: 10,
        remaining: 35,
        progress: 1,
        started_at: "2026-11-28 21:00:00.000000",
        completed_at: null,
        job_id: "job-audit-99",
        last_error: null,
        can_retry: false,
      },
    });
  });

  it("falls back to DEFAULT_CATALOG_QUALITY when engine payload is empty or malformed", async () => {
    engineMock.mockResolvedValueOnce(null);

    const response = await qualityRoute.GET({} as never);
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual(DEFAULT_CATALOG_QUALITY);
    expect(normalizeCatalogQuality(undefined)).toEqual(DEFAULT_CATALOG_QUALITY);
  });

  it("maps upstream EngineError and network failures through engineStatus", async () => {
    const cases: Array<{ error: unknown; expectedStatus: number; expectedMessage: string }> = [
      {
        error: new EngineError("Authentication required. Sign in again to continue.", 401),
        expectedStatus: 401,
        expectedMessage: "Authentication required. Sign in again to continue.",
      },
      {
        error: new EngineError("This page belongs to a different profile.", 409),
        expectedStatus: 409,
        expectedMessage: "This page belongs to a different profile.",
      },
      {
        error: new EngineError("Bookward's recommendation engine is unavailable.", 500),
        expectedStatus: 502,
        expectedMessage: "Bookward's recommendation engine is unavailable.",
      },
      {
        error: new EngineError("Bookward's recommendation engine is unavailable.", 503, true),
        expectedStatus: 503,
        expectedMessage: "Bookward's recommendation engine is unavailable.",
      },
      {
        error: "unexpected failure",
        expectedStatus: 503,
        expectedMessage: "Catalog quality could not be loaded.",
      },
    ];

    for (const { error, expectedStatus, expectedMessage } of cases) {
      engineMock.mockRejectedValueOnce(error);
      const response = await qualityRoute.GET({} as never);
      expect(response.status).toBe(expectedStatus);
      expect(await response.json()).toEqual({ message: expectedMessage });
    }
  });
});

describe("createCatalogQualityPoller", () => {
  const makeQualityPayload = (
    overrides: Partial<CatalogQuality["audit"]> = {},
    accepted = 80,
  ): CatalogQuality =>
    normalizeCatalogQuality({
      statuses: [{ quality_status: "accepted", count: accepted }],
      identifiers: { total: accepted, with_isbn13: accepted, with_catalog_match: accepted },
      flags: {},
      version: "candidate-quality-v4",
      audit: {
        status: "running",
        active: true,
        mode: "incremental",
        last_mode: "incremental",
        batch_size: 50,
        subbatch_size: 10,
        remaining: 25,
        progress: 0.5,
        started_at: "2026-11-28 21:00:00.000000",
        completed_at: null,
        job_id: "job-1",
        last_error: null,
        can_retry: false,
        ...overrides,
      },
    });

  it("polls /api/candidates/quality across 15 active ticks with zero invalidateAll calls and revalidates once on completion", async () => {
    vi.useFakeTimers();
    let overrideState = null as CatalogQuality | null;
    const invalidateMock = vi.fn();
    let tickCount = 0;

    const fetchMock = vi.fn().mockImplementation(async (_url: string, init?: RequestInit) => {
      tickCount += 1;
      expect(init?.headers).toEqual({ "x-bookward-profile": "profile-alpha" });
      expect(init?.signal).toBeInstanceOf(AbortSignal);
      const active = tickCount <= 15;
      return new Response(
        JSON.stringify(
          makeQualityPayload(
            {
              status: active ? "running" : "complete",
              active,
              remaining: active ? Math.max(1, 16 - tickCount) * 5 : 0,
              progress: active ? tickCount / 16 : 1,
            },
            80 + tickCount,
          ),
        ),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    });

    const poller = createCatalogQualityPoller({
      fetchImpl: fetchMock,
      getProfileHeaders: () => ({ "x-bookward-profile": "profile-alpha" }),
      onUpdate: (next) => {
        overrideState = next;
      },
      onResetOverride: () => {
        overrideState = null;
      },
      onInvalidate: invalidateMock,
    });

    const cleanup = poller.start();

    // Advance 15 active poll ticks (60 seconds): zero full-page invalidations.
    await vi.advanceTimersByTimeAsync(15 * CATALOG_QUALITY_POLL_INTERVAL_MS);
    expect(fetchMock).toHaveBeenCalledTimes(15);
    expect(invalidateMock).not.toHaveBeenCalled();
    expect(overrideState?.audit.active).toBe(true);
    expect(overrideState?.statuses).toEqual([{ quality_status: "accepted", count: 95 }]);

    // Tick 16 transitions audit.active -> false: sets override and calls invalidateAll once.
    await vi.advanceTimersByTimeAsync(CATALOG_QUALITY_POLL_INTERVAL_MS);
    expect(fetchMock).toHaveBeenCalledTimes(16);
    expect(overrideState?.audit.active).toBe(false);
    expect(overrideState?.audit.status).toBe("complete");
    expect(invalidateMock).toHaveBeenCalledTimes(1);

    // Further timer advances do not poll or revalidate again.
    await vi.advanceTimersByTimeAsync(3 * CATALOG_QUALITY_POLL_INTERVAL_MS);
    expect(fetchMock).toHaveBeenCalledTimes(16);
    expect(invalidateMock).toHaveBeenCalledTimes(1);

    cleanup();
  });

  it("skips overlapping ticks while a request is in flight and aborts active polls on stop", async () => {
    vi.useFakeTimers();
    let resolveInFlight: ((response: Response) => void) | null = null;
    let capturedSignal: AbortSignal | undefined;
    let overrideState: CatalogQuality | null = null;

    const fetchMock = vi.fn().mockImplementation((_url: string, init?: RequestInit) => {
      capturedSignal = init?.signal ?? undefined;
      return new Promise<Response>((resolve) => {
        resolveInFlight = resolve;
      });
    });

    const poller = createCatalogQualityPoller({
      fetchImpl: fetchMock,
      getProfileHeaders: () => ({ "x-bookward-profile": "profile-1" }),
      onUpdate: (next) => {
        overrideState = next;
      },
      onResetOverride: () => {
        overrideState = null;
      },
      onInvalidate: vi.fn(),
    });

    const cleanup = poller.start();

    // First tick starts an in-flight request; second and third ticks must be skipped.
    await vi.advanceTimersByTimeAsync(3 * CATALOG_QUALITY_POLL_INTERVAL_MS);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(capturedSignal?.aborted).toBe(false);

    // Leaving Settings / unmounting aborts the active request and ignores its resolution.
    cleanup();
    expect(capturedSignal?.aborted).toBe(true);

    resolveInFlight!(
      new Response(JSON.stringify(makeQualityPayload({ remaining: 10 })), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    await Promise.resolve();
    await Promise.resolve();
    expect(overrideState).toBeNull();
  });

  it("discards stale in-flight poll responses via generation counter when reset runs on action or profile change", async () => {
    vi.useFakeTimers();
    let currentProfile = "profile-1";
    let overrideState: CatalogQuality | null = makeQualityPayload({ remaining: 40 });
    let resolveStale: ((response: Response) => void) | null = null;
    let staleSignal: AbortSignal | undefined;

    const fetchMock = vi
      .fn()
      .mockImplementationOnce((_url: string, init?: RequestInit) => {
        staleSignal = init?.signal ?? undefined;
        return new Promise<Response>((resolve) => {
          resolveStale = resolve;
        });
      })
      .mockImplementationOnce(async (_url: string, init?: RequestInit) => {
        expect(init?.headers).toEqual({ "x-bookward-profile": "profile-2" });
        return new Response(
          JSON.stringify(makeQualityPayload({ mode: "full", remaining: 90 }, 120)),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      });

    const poller = createCatalogQualityPoller({
      fetchImpl: fetchMock,
      getProfileHeaders: () => ({ "x-bookward-profile": currentProfile }),
      onUpdate: (next) => {
        overrideState = next;
      },
      onResetOverride: () => {
        overrideState = null;
      },
      onInvalidate: vi.fn(),
    });

    const cleanup = poller.start();
    await vi.advanceTimersByTimeAsync(CATALOG_QUALITY_POLL_INTERVAL_MS);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // Simulate profile switch / form action updating data.catalogQuality while poll 1 is in flight.
    currentProfile = "profile-2";
    poller.reset();
    expect(overrideState).toBeNull();
    expect(staleSignal?.aborted).toBe(true);

    // Resolve stale response from profile-1 (even if transport ignored abort): must be discarded.
    resolveStale!(
      new Response(
        JSON.stringify(makeQualityPayload({ active: false, status: "complete", remaining: 0 })),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    await Promise.resolve();
    await Promise.resolve();
    expect(overrideState).toBeNull();

    // Next 4s tick polls cleanly under profile-2 and applies fresh state.
    await vi.advanceTimersByTimeAsync(CATALOG_QUALITY_POLL_INTERVAL_MS);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(overrideState).toMatchObject({
      statuses: [{ quality_status: "accepted", count: 120 }],
      audit: expect.objectContaining({ active: true, mode: "full", remaining: 90 }),
    });

    cleanup();
  });

  it("stops polling and calls invalidateAll once on 401 or 409 while keeping counts across transient 5xx errors", async () => {
    vi.useFakeTimers();
    for (const terminalStatus of [401, 409]) {
      let overrideState: CatalogQuality | null = makeQualityPayload({ remaining: 30 }, 75);
      let stopped = false;
      const invalidateMock = vi.fn();
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(
          new Response(JSON.stringify({ message: "Engine busy" }), {
            status: 503,
            headers: { "content-type": "application/json" },
          }),
        )
        .mockRejectedValueOnce(new TypeError("network hiccup"))
        .mockResolvedValueOnce(
          new Response(JSON.stringify({ message: "Session or profile mismatch" }), {
            status: terminalStatus,
            headers: { "content-type": "application/json" },
          }),
        );

      const poller = createCatalogQualityPoller({
        fetchImpl: fetchMock,
        getProfileHeaders: () => ({ "x-bookward-profile": "profile-1" }),
        onUpdate: (next) => {
          overrideState = next;
        },
        onResetOverride: () => {
          overrideState = null;
          stopped = false;
        },
        onStop: () => {
          stopped = true;
        },
        onInvalidate: invalidateMock,
      });

      const cleanup = poller.start();

      // Tick 1 (503) and Tick 2 (network error): keep existing counts, no invalidateAll.
      await vi.advanceTimersByTimeAsync(2 * CATALOG_QUALITY_POLL_INTERVAL_MS);
      expect(fetchMock).toHaveBeenCalledTimes(2);
      expect(overrideState?.statuses).toEqual([{ quality_status: "accepted", count: 75 }]);
      expect(stopped).toBe(false);
      expect(invalidateMock).not.toHaveBeenCalled();

      // Tick 3 (401 or 409): stops polling and calls invalidateAll once.
      await vi.advanceTimersByTimeAsync(CATALOG_QUALITY_POLL_INTERVAL_MS);
      expect(fetchMock).toHaveBeenCalledTimes(3);
      expect(stopped).toBe(true);
      expect(invalidateMock).toHaveBeenCalledTimes(1);

      // Subsequent ticks do not fire while stopped.
      await vi.advanceTimersByTimeAsync(3 * CATALOG_QUALITY_POLL_INTERVAL_MS);
      expect(fetchMock).toHaveBeenCalledTimes(3);
      expect(invalidateMock).toHaveBeenCalledTimes(1);

      cleanup();
    }
  });
});
