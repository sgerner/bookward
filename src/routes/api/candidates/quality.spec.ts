import { afterEach, describe, expect, it, vi } from "vitest";
import {
  CATALOG_QUALITY_POLL_INTERVAL_MS,
  createCatalogQualityPoller,
  DEFAULT_CATALOG_QUALITY,
  getQuarantinedOutageCount,
  normalizeCatalogQuality,
  type CatalogQuality,
} from "#lib/catalog-quality.js";
import { EngineError } from "#lib/server/engine.js";

const { engineMock } = vi.hoisted(() => ({
  engineMock: vi.fn(),
}));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import * as qualityRoute from "./quality/+server";
import { GET } from "./quality/+server";

afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

describe("GET /api/candidates/quality", () => {
  it("returns normalized catalog quality summary with private no-store caching and zero overview calls", async () => {
    expect("POST" in qualityRoute).toBe(false);
    expect("PUT" in qualityRoute).toBe(false);
    expect("DELETE" in qualityRoute).toBe(false);

    engineMock.mockResolvedValueOnce({
      statuses: [
        { quality_status: "accepted", count: 120 },
        { quality_status: "quarantine", count: 8 },
        { quality_status: 42, count: "bad" },
      ],
      identifiers: { total: 128, with_isbn13: 105, with_catalog_match: 118 },
      flags: { catalog_unmatched: 10, ignored_nan: Number.NaN },
      version: "candidate-quality-v4",
      audit: {
        status: "running",
        active: true,
        mode: "full",
        last_mode: "full",
        batch_size: 50,
        subbatch_size: 10,
        remaining: 35.8,
        progress: 0.72,
        started_at: "2026-11-28T10:00:00Z",
        completed_at: "",
        job_id: "job-audit-99",
        last_error: "",
        can_retry: false,
      },
    });

    const response = await GET({} as never);
    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(engineMock).toHaveBeenCalledTimes(1);
    expect(engineMock).toHaveBeenCalledWith("/api/candidates/quality");
    expect(await response.json()).toEqual({
      statuses: [
        { quality_status: "accepted", count: 120 },
        { quality_status: "quarantine", count: 8 },
      ],
      identifiers: { total: 128, with_isbn13: 105, with_catalog_match: 118 },
      flags: { catalog_unmatched: 10 },
      version: "candidate-quality-v4",
      audit: {
        status: "running",
        active: true,
        mode: "full",
        last_mode: "full",
        batch_size: 50,
        subbatch_size: 10,
        remaining: 35,
        progress: 0.72,
        started_at: "2026-11-28T10:00:00Z",
        completed_at: null,
        job_id: "job-audit-99",
        last_error: null,
        can_retry: false,
      },
    });
  });

  it("falls back to DEFAULT_CATALOG_QUALITY when engine payload is empty or malformed", async () => {
    engineMock.mockResolvedValueOnce(null);

    const response = await GET({} as never);
    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(await response.json()).toEqual(DEFAULT_CATALOG_QUALITY);
    expect(normalizeCatalogQuality(undefined)).toEqual(DEFAULT_CATALOG_QUALITY);
  });

  it("normalizes quarantine_outage_count and computes getQuarantinedOutageCount with flag fallbacks", () => {
    const withExplicitOutage = normalizeCatalogQuality({
      statuses: [
        { quality_status: "accepted", count: 4 },
        { quality_status: "quarantine", count: 5 },
      ],
      quarantine_outage_count: 3.9,
      flags: {
        catalog_provider_unavailable: 7,
        catalog_provider_rate_limited: 2,
      },
    });
    expect(withExplicitOutage.quarantine_outage_count).toBe(3);
    expect(getQuarantinedOutageCount(withExplicitOutage)).toBe(3);

    const withFallbackFlags = normalizeCatalogQuality({
      statuses: [
        { quality_status: "accepted", count: 10 },
        { quality_status: "quarantine", count: 4 },
      ],
      flags: {
        catalog_provider_unavailable: 3,
        catalog_provider_rate_limited: 6,
      },
    });
    expect("quarantine_outage_count" in withFallbackFlags).toBe(false);
    expect(getQuarantinedOutageCount(withFallbackFlags)).toBe(4);

    const zeroQuarantined = normalizeCatalogQuality({
      statuses: [{ quality_status: "accepted", count: 10 }],
      quarantine_outage_count: 2,
      flags: { catalog_provider_unavailable: 5 },
    });
    expect(getQuarantinedOutageCount(zeroQuarantined)).toBe(0);
  });

  it("forwards engine error status with a clean JSON message and maps upstream EngineError codes", async () => {
    const cases: Array<{
      error: unknown;
      expectedStatus: number;
      expectedMessage: string;
    }> = [
      {
        error: new EngineError("Engine temporarily unavailable.", 503, true),
        expectedStatus: 503,
        expectedMessage: "Engine temporarily unavailable.",
      },
      {
        error: new EngineError(
          "Authentication required. Sign in again to continue.",
          401,
        ),
        expectedStatus: 401,
        expectedMessage: "Authentication required. Sign in again to continue.",
      },
      {
        error: new EngineError("This page belongs to a different profile.", 409),
        expectedStatus: 409,
        expectedMessage: "This page belongs to a different profile.",
      },
      {
        error: new EngineError(
          "Bookward's recommendation engine is unavailable.",
          500,
        ),
        expectedStatus: 502,
        expectedMessage: "Bookward's recommendation engine is unavailable.",
      },
      {
        error: "unexpected failure",
        expectedStatus: 503,
        expectedMessage: "Catalog quality status could not be loaded.",
      },
    ];

    for (const { error, expectedStatus, expectedMessage } of cases) {
      engineMock.mockRejectedValueOnce(error);
      const response = await GET({} as never);
      expect(response.status).toBe(expectedStatus);
      expect(response.headers.get("cache-control")).toBe("private, no-store");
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
      identifiers: {
        total: accepted,
        with_isbn13: accepted,
        with_catalog_match: accepted,
      },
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

  it("polls /api/candidates/quality across 15 active ticks with zero refreshAll calls and revalidates once on completion", async () => {
    vi.useFakeTimers();
    let overrideState = null as CatalogQuality | null;
    const invalidateMock = vi.fn();
    let tickCount = 0;

    const fetchMock = vi
      .fn()
      .mockImplementation(async (_url: string, init?: RequestInit) => {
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
    expect(overrideState?.statuses).toEqual([
      { quality_status: "accepted", count: 95 },
    ]);

    // Tick 16 transitions audit.active -> false: sets override and calls refreshAll once.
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

  it("stops polling without calling refreshAll when an audit transitions to failed or paused", async () => {
    vi.useFakeTimers();
    let overrideState = null as CatalogQuality | null;
    const invalidateMock = vi.fn();
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify(
          makeQualityPayload({
            status: "failed",
            active: false,
            remaining: 20,
            last_error: "Catalog upstream timeout",
            can_retry: true,
          }),
        ),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );

    const poller = createCatalogQualityPoller({
      fetchImpl: fetchMock,
      getProfileHeaders: () => ({ "x-bookward-profile": "profile-1" }),
      onUpdate: (next) => {
        overrideState = next;
      },
      onResetOverride: () => {
        overrideState = null;
      },
      onInvalidate: invalidateMock,
    });

    const cleanup = poller.start();
    await vi.advanceTimersByTimeAsync(3 * CATALOG_QUALITY_POLL_INTERVAL_MS);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(overrideState?.audit).toMatchObject({
      status: "failed",
      active: false,
      last_error: "Catalog upstream timeout",
      can_retry: true,
    });
    expect(invalidateMock).not.toHaveBeenCalled();
    cleanup();
  });

  it("skips overlapping ticks while a request is in flight and aborts active polls on stop", async () => {
    vi.useFakeTimers();
    let resolveInFlight: ((response: Response) => void) | null = null;
    let capturedSignal: AbortSignal | undefined;
    let overrideState: CatalogQuality | null = null;

    const fetchMock = vi
      .fn()
      .mockImplementation((_url: string, init?: RequestInit) => {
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
        headers: { "content-type": "application/json" } },
      ),
    );
    await Promise.resolve();
    await Promise.resolve();
    expect(overrideState).toBeNull();
  });

  it("discards stale in-flight poll responses via generation counter when reset runs on action or profile change", async () => {
    vi.useFakeTimers();
    let currentProfile = "profile-1";
    let overrideState: CatalogQuality | null = makeQualityPayload({
      remaining: 40,
    });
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
          JSON.stringify(
            makeQualityPayload({ mode: "full", remaining: 90 }, 120),
          ),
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

    // Simulate profile switch / form action updating catalogQuality while poll 1 is in flight.
    currentProfile = "profile-2";
    poller.reset();
    expect(overrideState).toBeNull();
    expect(staleSignal?.aborted).toBe(true);

    // Resolve stale response from profile-1 (even if transport ignored abort): must be discarded.
    resolveStale!(
      new Response(
        JSON.stringify(
          makeQualityPayload({ active: false, status: "complete", remaining: 0 }),
        ),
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
      audit: expect.objectContaining({
        active: true,
        mode: "full",
        remaining: 90,
      }),
    });

    cleanup();
  });

  it("stops polling and calls refreshAll once on 401 or 409 while keeping counts across transient 5xx errors", async () => {
    vi.useFakeTimers();
    for (const terminalStatus of [401, 409]) {
      let overrideState: CatalogQuality | null = makeQualityPayload(
        { remaining: 30 },
        75,
      );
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
          new Response(
            JSON.stringify({ message: "Session or profile mismatch" }),
            {
              status: terminalStatus,
              headers: { "content-type": "application/json" },
            },
          ),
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

      // Tick 1 (503) and Tick 2 (network error): keep existing counts, no refreshAll.
      await vi.advanceTimersByTimeAsync(2 * CATALOG_QUALITY_POLL_INTERVAL_MS);
      expect(fetchMock).toHaveBeenCalledTimes(2);
      expect(overrideState?.statuses).toEqual([
        { quality_status: "accepted", count: 75 },
      ]);
      expect(stopped).toBe(false);
      expect(invalidateMock).not.toHaveBeenCalled();

      // Tick 3 (401 or 409): stops polling and calls refreshAll once.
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
