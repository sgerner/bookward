import { afterEach, describe, expect, it, vi } from "vitest";
import { EngineError } from "#lib/server/engine.js";

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import * as authorSummaryRoute from "./authors/summary/+server";

afterEach(() => vi.clearAllMocks());

describe("authors summary endpoint", () => {
  it("proxies GET /api/authors/summary with author and key query parameters", async () => {
    expect("POST" in authorSummaryRoute).toBe(false);
    engineMock.mockResolvedValue({
      display_name: "Tamsyn Muir",
      canonical_key: "tamsyn muir",
      followed: true,
      muted: false,
      read_count: 2,
      average_rating: 4.5,
      upcoming_count: 1,
      counts: { read: 2, shortlist: 1, discover: 1, past_decisions: 0 },
      read: [],
      shortlist: [],
      discover: [],
      past_decisions: [],
    });

    const url = new URL(
      "http://localhost/api/authors/summary?author=Tamsyn%20Muir&key=tamsyn%20muir",
    );
    const response = await authorSummaryRoute.GET({ url } as never);
    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/authors/summary?author=Tamsyn+Muir&key=tamsyn+muir",
    );
    expect(await response.json()).toEqual(
      expect.objectContaining({
        display_name: "Tamsyn Muir",
        canonical_key: "tamsyn muir",
        followed: true,
        muted: false,
      }),
    );
  });

  it("returns 400 without calling the engine when neither author nor key is provided", async () => {
    const url = new URL("http://localhost/api/authors/summary");
    const response = await authorSummaryRoute.GET({ url } as never);
    expect(response.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();
    expect(await response.json()).toEqual({
      message: "Author name or key is required.",
    });
  });

  it("passes a narrator or translator role through to the engine", async () => {
    engineMock.mockResolvedValue({ role: "narrator" });
    const url = new URL(
      "http://localhost/api/authors/summary?role=narrator&author=Moira%20Quirk",
    );
    await authorSummaryRoute.GET({ url } as never);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/authors/summary?author=Moira+Quirk&role=narrator",
    );
  });

  it("propagates engine error status codes", async () => {
    engineMock.mockRejectedValue(new EngineError("Engine unavailable", 503));
    const url = new URL("http://localhost/api/authors/summary?author=Tamsyn%20Muir");
    const response = await authorSummaryRoute.GET({ url } as never);
    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({ message: "Engine unavailable" });
  });
});
