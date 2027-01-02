import { afterEach, describe, expect, it, vi } from "vitest";
import { EngineError } from "#lib/server/engine.js";

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...(await importOriginal<typeof import("#lib/server/engine.js")>()),
  engine: engineMock,
}));

import * as backlistRoute from "./series/backlist/+server";
import * as shortlistRoute from "./series/backlist/shortlist/+server";

afterEach(() => vi.clearAllMocks());

describe("series backlist endpoint", () => {
  it("proxies GET /api/series/backlist with author and pagination parameters", async () => {
    engineMock.mockResolvedValue({
      status: "ok",
      series: "The Locked Tomb",
      canonical_key: "the locked tomb",
      author: "Tamsyn Muir",
      missing_volumes: ["2"],
      total_works: 4,
      offset: 0,
      limit: 20,
      has_more: false,
      next_offset: null,
      cached: false,
      unread_count: 1,
      works: [],
    });

    const url = new URL(
      "http://localhost/api/series/backlist?series=The%20Locked%20Tomb&key=the%20locked%20tomb&author=Tamsyn%20Muir&offset=0&limit=20",
    );
    const response = await backlistRoute.GET({ url } as never);
    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/series/backlist?series=The+Locked+Tomb&key=the+locked+tomb&author=Tamsyn+Muir&offset=0&limit=20",
    );
  });

  it("returns 400 when neither series nor key is provided", async () => {
    const url = new URL("http://localhost/api/series/backlist");
    const response = await backlistRoute.GET({ url } as never);
    expect(response.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();
  });

  it("propagates engine 502 errors", async () => {
    engineMock.mockRejectedValue(new EngineError("Open Library unavailable", 502));
    const url = new URL("http://localhost/api/series/backlist?series=The%20Locked%20Tomb");
    const response = await backlistRoute.GET({ url } as never);
    expect(response.status).toBe(502);
    expect(await response.json()).toEqual({ message: "Open Library unavailable" });
  });
});

describe("series backlist shortlist endpoint", () => {
  it("proxies POST /api/series/backlist/shortlist with series metadata", async () => {
    engineMock.mockResolvedValue({
      candidate: { id: 902, title: "Harrow the Ninth", status: "saved" },
      already_shortlisted: false,
      work_id: "/works/OL202W",
      decision_id: 55,
      previous_status: "new",
    });

    const request = new Request("http://localhost/api/series/backlist/shortlist", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        title: "Harrow the Ninth",
        author: "Tamsyn Muir",
        work_id: "/works/OL202W",
        first_publication_year: 2020,
        series_name: "The Locked Tomb",
        series_volume: "2",
      }),
    });
    const response = await shortlistRoute.POST({ request } as never);
    expect(response.status).toBe(200);
    expect(engineMock).toHaveBeenCalledWith(
      "/api/series/backlist/shortlist",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          title: "Harrow the Ninth",
          author: "Tamsyn Muir",
          work_id: "/works/OL202W",
          first_publication_year: 2020,
          series_name: "The Locked Tomb",
          series_volume: "2",
        }),
      }),
    );
    expect(await response.json()).toEqual({
      candidate: { id: 902, title: "Harrow the Ninth", status: "saved" },
      already_shortlisted: false,
      work_id: "/works/OL202W",
      decision_id: 55,
      previous_status: "new",
    });
  });

  it("returns 400 when title or author is missing", async () => {
    const request = new Request("http://localhost/api/series/backlist/shortlist", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ title: "", author: "Tamsyn Muir" }),
    });
    const response = await shortlistRoute.POST({ request } as never);
    expect(response.status).toBe(400);
    expect(engineMock).not.toHaveBeenCalled();
  });

  it("propagates 409 conflict when book is already read", async () => {
    engineMock.mockRejectedValue(
      new EngineError("This book is already in your Reading History.", 409),
    );
    const request = new Request("http://localhost/api/series/backlist/shortlist", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        title: "Gideon the Ninth",
        author: "Tamsyn Muir",
        work_id: "/works/OL201W",
      }),
    });
    const response = await shortlistRoute.POST({ request } as never);
    expect(response.status).toBe(409);
    expect(await response.json()).toEqual({
      message: "This book is already in your Reading History.",
    });
  });
});
