import { afterEach, describe, expect, it, vi } from "vitest";
import { EngineError } from "#lib/server/engine.js";

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import * as startedSeriesRoute from "./reading-history/started-series/+server";

afterEach(() => vi.clearAllMocks());

describe("reading-history started-series endpoint", () => {
  it("proxies GET /api/reading-history/started-series and returns items", async () => {
    expect("POST" in startedSeriesRoute).toBe(false);
    engineMock.mockResolvedValue([
      {
        series_key: "the locked tomb",
        display_name: "The Locked Tomb",
        author: "Tamsyn Muir",
        read_volumes: ["1", "3"],
        latest_volume: "3",
        missing_volumes: ["2"],
        entries: [
          {
            title: "Gideon the Ninth (The Locked Tomb, #1)",
            volume: "1",
            role: "core",
            status: "read",
            first_publication_year: 2019,
          },
          {
            title: "Nona the Ninth (The Locked Tomb, #3)",
            volume: "3",
            role: "core",
            status: "read",
            first_publication_year: 2022,
          },
        ],
        read_count: 2,
        discover_count: 1,
        shortlist_count: 0,
        upcoming_count: 1,
        next_candidate_title: "Alecto the Ninth (The Locked Tomb, #4)",
        next_candidate_volume: "4",
      },
    ]);

    const response = await startedSeriesRoute.GET({} as never);
    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith("/api/reading-history/started-series");
    expect(await response.json()).toEqual({
      items: [
        expect.objectContaining({
          series_key: "the locked tomb",
          display_name: "The Locked Tomb",
          latest_volume: "3",
          discover_count: 1,
          upcoming_count: 1,
        }),
      ],
    });
  });

  it("propagates engine error status codes", async () => {
    engineMock.mockRejectedValue(new EngineError("Engine unavailable", 503));
    const response = await startedSeriesRoute.GET({} as never);
    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({ message: "Engine unavailable" });
  });
});
