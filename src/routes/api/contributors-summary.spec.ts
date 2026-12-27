import { afterEach, describe, expect, it, vi } from "vitest";
import { EngineError } from "#lib/server/engine.js";

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import * as contributorSummaryRoute from "./contributors/summary/+server";

afterEach(() => vi.clearAllMocks());

describe("contributors summary endpoint", () => {
  it("proxies GET /api/contributors/summary with role, name, and key query parameters", async () => {
    expect("POST" in contributorSummaryRoute).toBe(false);
    engineMock.mockResolvedValue({
      role: "narrator",
      display_name: "Moira Quirk",
      canonical_key: "moira quirk",
      note: "Great pacing",
      note_updated_at: "2026-12-26 12:00:00",
      read_count: 2,
      average_rating: 4.5,
      counts: { read: 2, shortlist: 1, discover: 1, past_decisions: 0 },
      read: [],
      shortlist: [],
      discover: [],
      past_decisions: [],
    });

    const url = new URL(
      "http://localhost/api/contributors/summary?role=Narrator&name=Moira%20Quirk&key=moira%20quirk",
    );
    const response = await contributorSummaryRoute.GET({ url } as never);
    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/contributors/summary?role=narrator&name=Moira+Quirk&key=moira+quirk",
    );
    expect(await response.json()).toEqual(
      expect.objectContaining({
        role: "narrator",
        display_name: "Moira Quirk",
        canonical_key: "moira quirk",
        average_rating: 4.5,
      }),
    );
  });

  it("returns 400 without calling the engine when role is missing or invalid", async () => {
    for (const query of ["?name=Moira%20Quirk", "?role=author&name=Moira%20Quirk"]) {
      const url = new URL(`http://localhost/api/contributors/summary${query}`);
      const response = await contributorSummaryRoute.GET({ url } as never);
      expect(response.status).toBe(400);
      expect(engineMock).not.toHaveBeenCalled();
    }
  });

  it("returns 400 without calling the engine when name/key is missing or over-length", async () => {
    const missingUrl = new URL(
      "http://localhost/api/contributors/summary?role=translator",
    );
    const missingRes = await contributorSummaryRoute.GET({
      url: missingUrl,
    } as never);
    expect(missingRes.status).toBe(400);

    const longUrl = new URL(
      `http://localhost/api/contributors/summary?role=translator&name=${"a".repeat(257)}`,
    );
    const longRes = await contributorSummaryRoute.GET({ url: longUrl } as never);
    expect(longRes.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();
  });

  it("propagates engine error status codes", async () => {
    engineMock.mockRejectedValue(new EngineError("Engine unavailable", 503));
    const url = new URL(
      "http://localhost/api/contributors/summary?role=translator&name=Emily%20Wilson",
    );
    const response = await contributorSummaryRoute.GET({ url } as never);
    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({ message: "Engine unavailable" });
  });
});
