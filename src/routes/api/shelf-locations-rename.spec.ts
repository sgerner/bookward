import { describe, expect, it, vi, beforeEach } from "vitest";

const engineMock = vi.fn();

vi.mock("#lib/server/engine.js", () => ({
  engine: (...args: unknown[]) => engineMock(...args),
  engineStatus: (error: unknown) =>
    error && typeof error === "object" && "status" in error
      ? Number((error as { status: number }).status)
      : 500,
}));

import { POST } from "./shelf-locations/rename/+server.js";

function makeRequest(body: unknown) {
  return new Request("http://localhost/api/shelf-locations/rename", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
}

describe("POST /api/shelf-locations/rename", () => {
  beforeEach(() => {
    engineMock.mockReset();
  });

  it("validates required non-empty paths and rejects invalid payloads", async () => {
    const emptyRes = await POST({
      request: makeRequest({ from_path: "  ", to_path: "Study" }),
    } as never);
    expect(emptyRes.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();

    const tooLongRes = await POST({
      request: makeRequest({ from_path: "Office", to_path: "A".repeat(121) }),
    } as never);
    expect(tooLongRes.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();

    const badFlagRes = await POST({
      request: makeRequest({
        from_path: "Office",
        to_path: "Study",
        include_descendants: "yes",
      }),
    } as never);
    expect(badFlagRes.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();
  });

  it("normalizes delimited paths and forwards to the engine", async () => {
    engineMock.mockResolvedValue({
      from_path: "Office > Tall Case",
      to_path: "Study > Tall Case",
      include_descendants: true,
      updated_copies: 2,
      updated_reads: 1,
      updated_candidates: 1,
      total_updated: 4,
    });

    const res = await POST({
      request: makeRequest({
        from_path: " Office >  Tall Case ",
        to_path: "Study>Tall Case",
      }),
    } as never);

    expect(res.status).toBe(200);
    expect(await res.json()).toEqual({
      from_path: "Office > Tall Case",
      to_path: "Study > Tall Case",
      include_descendants: true,
      updated_copies: 2,
      updated_reads: 1,
      updated_candidates: 1,
      total_updated: 4,
    });
    expect(engineMock).toHaveBeenCalledWith("/api/shelf-locations/rename", {
      method: "POST",
      body: JSON.stringify({
        from_path: "Office > Tall Case",
        to_path: "Study > Tall Case",
        include_descendants: true,
      }),
    });
  });
});
