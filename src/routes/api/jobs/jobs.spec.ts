import { afterEach, describe, expect, it, vi } from "vitest";
import { GET } from "./[id]/+server";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("GET /api/jobs/[id]", () => {
  it("rejects malformed or path-traversal job IDs before calling the engine", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    for (const badId of ["", "../overview", "job/123", "job id"]) {
      const response = await GET({ params: { id: badId } } as never);
      expect(response.status).toBe(400);
      expect(response.headers.get("cache-control")).toBe("private, no-store");
      await expect(response.json()).resolves.toEqual({
        message: "Invalid job ID.",
      });
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("parses JSON result strings, strips worker lease fields, and scrubs internal error leaks", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          id: "550e8400-e29b-41d4-a716-446655440000",
          kind: "source:14",
          status: "complete",
          progress: null,
          result: JSON.stringify({
            collected: 8,
            scored: 8,
            source_id: 14,
            lease_token: "worker-secret-lease",
            errors: [
              {
                id: 14,
                error: "sqlite3.OperationalError: /data/profiles/u1.db locked",
              },
            ],
          }),
          error:
            'Traceback (most recent call last):\n  File "/app/main.py", line 9',
          created_at: "2026-04-12T10:00:00Z",
          started_at: "2026-04-12T10:00:01Z",
          finished_at: "2026-04-12T10:00:04Z",
          heartbeat_at: "2026-04-12T10:00:03Z",
          lease_token: "worker-secret-lease",
          attempts: 1,
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET({
      params: { id: "550e8400-e29b-41d4-a716-446655440000" },
    } as never);

    expect(response.status).toBe(200);
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    const body = await response.json();
    expect(body).toEqual({
      id: "550e8400-e29b-41d4-a716-446655440000",
      kind: "source:14",
      status: "complete",
      progress: null,
      result: {
        collected: 8,
        scored: 8,
        source_id: 14,
        errors: [
          {
            id: 14,
            error: "The request could not be completed.",
          },
        ],
      },
      error: "The request could not be completed.",
      created_at: "2026-04-12T10:00:00Z",
      started_at: "2026-04-12T10:00:01Z",
      finished_at: "2026-04-12T10:00:04Z",
    });
    expect("lease_token" in body).toBe(false);
    expect("heartbeat_at" in body).toBe(false);
    expect("attempts" in body).toBe(false);
  });

  it("normalizes terminal status variants (done, error, cancelled, canceled, aborted) and error/finished_at fallbacks", async () => {
    const cases: Array<{
      raw: Record<string, unknown>;
      expected: "queued" | "running" | "complete" | "failed";
    }> = [
      { raw: { status: "done" }, expected: "complete" },
      { raw: { status: "completed" }, expected: "complete" },
      { raw: { status: "error" }, expected: "failed" },
      { raw: { status: "cancelled" }, expected: "failed" },
      { raw: { status: "canceled" }, expected: "failed" },
      { raw: { status: "aborted" }, expected: "failed" },
      {
        raw: { status: "unknown", error: "Feed timed out" },
        expected: "failed",
      },
      {
        raw: { status: "unknown", finished_at: "2026-04-12T10:00:04Z" },
        expected: "complete",
      },
      { raw: { status: "unknown" }, expected: "queued" },
    ];
    const fetchMock = vi.fn().mockImplementation(() => {
      const next = cases.shift()!;
      return Promise.resolve(
        new Response(JSON.stringify(next.raw), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    const expectedList = [
      "complete",
      "complete",
      "failed",
      "failed",
      "failed",
      "failed",
      "failed",
      "complete",
      "queued",
    ];
    for (const expected of expectedList) {
      const response = await GET({ params: { id: "job-variant" } } as never);
      expect(response.status).toBe(200);
      await expect(response.json()).resolves.toMatchObject({
        status: expected,
      });
    }
  });

  it("propagates 404 for unknown or cross-profile jobs and 503 when the engine is unavailable", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Job not found" }), {
          status: 404,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockRejectedValueOnce(new TypeError("connect ECONNREFUSED"));
    vi.stubGlobal("fetch", fetchMock);

    const notFound = await GET({ params: { id: "job-missing" } } as never);
    expect(notFound.status).toBe(404);
    expect(notFound.headers.get("cache-control")).toBe("private, no-store");
    await expect(notFound.json()).resolves.toEqual({
      message: "Job not found",
    });

    const unavailable = await GET({ params: { id: "job-down" } } as never);
    expect(unavailable.status).toBe(503);
    expect(unavailable.headers.get("cache-control")).toBe("private, no-store");
  });
});
