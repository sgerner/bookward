import { afterEach, describe, expect, it, vi } from "vitest";
import { EngineError } from "#lib/server/engine.js";
import { handle } from "../../hooks.server";

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import { GET } from "./jobs/[id]/+server";

afterEach(() => {
  vi.clearAllMocks();
  vi.unstubAllGlobals();
});

function eventFor(request: Request, session?: string) {
  return {
    url: new URL(request.url),
    request,
    locals: {},
    cookies: {
      get: (name: string) => (name === "bookward_session" ? session : undefined),
      set: vi.fn(),
      delete: vi.fn(),
    },
  } as never;
}

describe("GET /api/jobs/[id]", () => {
  it("proxies job status and omits internal worker lease fields", async () => {
    engineMock.mockResolvedValueOnce({
      id: "job-score-42",
      kind: "score",
      status: "complete",
      error: null,
      created_at: "2026-10-01T12:00:00Z",
      started_at: "2026-10-01T12:00:01Z",
      finished_at: "2026-10-01T12:00:02Z",
      lease_token: "internal-secret-lease",
      heartbeat_at: "2026-10-01T12:00:01Z",
      attempts: 1,
    });

    const response = await GET({ params: { id: "job-score-42" } } as never);
    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/jobs/job-score-42");
    expect(await response.json()).toEqual({
      id: "job-score-42",
      kind: "score",
      status: "complete",
      error: null,
      created_at: "2026-10-01T12:00:00Z",
      started_at: "2026-10-01T12:00:01Z",
      finished_at: "2026-10-01T12:00:02Z",
    });
  });

  it("rejects malformed job IDs with 400 and forwards upstream engine statuses", async () => {
    for (const invalidId of ["", "   ", "../settings", "job/extra", "-bad", "job id"]) {
      const badResponse = await GET({ params: { id: invalidId } } as never);
      expect(badResponse.status).toBe(400);
    }
    expect(engineMock).not.toHaveBeenCalled();

    engineMock.mockRejectedValueOnce(new EngineError("Job not found", 404));
    const missingResponse = await GET({ params: { id: "missing-job-1" } } as never);
    expect(missingResponse.status).toBe(404);
    expect(await missingResponse.json()).toEqual({ message: "Job not found" });

    engineMock.mockRejectedValueOnce(new EngineError("Engine unavailable", 503));
    const unavailableResponse = await GET({ params: { id: "queued-job-2" } } as never);
    expect(unavailableResponse.status).toBe(503);
    expect(await unavailableResponse.json()).toEqual({ message: "Engine unavailable" });
  });

  it("requires an authenticated browser session and enforces x-bookward-profile mismatch protection", async () => {
    const unauthResponse = await handle({
      event: eventFor(new Request("http://bookward.test/api/jobs/job-score-1")),
      resolve: vi.fn(),
    } as never);
    expect(unauthResponse.status).toBe(401);

    engineMock.mockImplementation(async (path: string) => {
      if (path === "/auth/me") {
        return {
          id: "alice",
          profile_id: "alice-profile",
          username: "alice",
          display_name: "Alice",
          role: "user",
          must_change_password: false,
        };
      }
      if (path === "/api/jobs/job-score-1") {
        return {
          id: "job-score-1",
          kind: "score",
          status: "running",
          error: null,
        };
      }
      throw new EngineError("Unexpected path", 404);
    });

    const resolve = vi.fn(() =>
      GET({ params: { id: "job-score-1" } } as never),
    );

    const mismatchResponse = await handle({
      event: eventFor(
        new Request("http://bookward.test/api/jobs/job-score-1", {
          headers: { "x-bookward-profile": "bob-profile" },
        }),
        "valid-session",
      ),
      resolve,
    } as never);
    expect(mismatchResponse.status).toBe(409);
    expect(resolve).not.toHaveBeenCalled();

    const okResponse = await handle({
      event: eventFor(
        new Request("http://bookward.test/api/jobs/job-score-1", {
          headers: { "x-bookward-profile": "alice-profile" },
        }),
        "valid-session",
      ),
      resolve,
    } as never);
    expect(okResponse.status).toBe(200);
    expect(okResponse.headers.get("cache-control")).toBe("private, no-store");
    expect(await okResponse.json()).toEqual(
      expect.objectContaining({ id: "job-score-1", kind: "score", status: "running" }),
    );
  });
});
