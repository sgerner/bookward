import { afterEach, describe, expect, it, vi } from "vitest";
import { EngineError } from "#lib/server/engine.js";

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import { GET } from "./jobs/[id]/+server";

afterEach(() => vi.clearAllMocks());

describe("GET /api/jobs/[id]", () => {
  it("forwards valid job status lookups and strips unexpected fields", async () => {
    engineMock.mockResolvedValueOnce({
      id: "score-job-42",
      kind: "score",
      status: "complete",
      error: null,
      created_at: "2026-09-24T12:00:00Z",
      updated_at: "2026-09-24T12:00:02Z",
      payload: '{"internal":"hidden"}',
    });

    const response = await GET({
      params: { id: "score-job-42" },
    } as never);

    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/jobs/score-job-42");
    expect(await response.json()).toEqual({
      id: "score-job-42",
      kind: "score",
      status: "complete",
      error: null,
      created_at: "2026-09-24T12:00:00Z",
      updated_at: "2026-09-24T12:00:02Z",
    });
  });

  it("rejects empty, malformed, or path-traversal job IDs with 400", async () => {
    for (const invalidId of [
      "",
      "   ",
      "../settings",
      "job/123",
      "job?status=complete",
      "a".repeat(129),
    ]) {
      const response = await GET({
        params: { id: invalidId },
      } as never);
      expect(response.status).toBe(400);
    }
    expect(engineMock).not.toHaveBeenCalled();
  });

  it("forwards upstream EngineError status codes and messages", async () => {
    engineMock.mockRejectedValueOnce(new EngineError("Job not found", 404));

    const response = await GET({
      params: { id: "missing-job-1" },
    } as never);

    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ message: "Job not found" });
  });
});
