import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { engine } from "#lib/server/engine.js";
import { GET } from "./+server";
import { GET as resurfaceGET } from "./resurface/+server";

const mockedEngine = vi.mocked(engine);

function makeSearchEvent(queryString = "") {
  const url = new URL(
    `http://bookward.test/api/quotes${queryString ? `?${queryString}` : ""}`,
  );
  return {
    url,
    request: new Request(url.toString()),
  } as unknown as Parameters<typeof GET>[0];
}

function makeResurfaceEvent(queryString = "") {
  const url = new URL(
    `http://bookward.test/api/quotes/resurface${queryString ? `?${queryString}` : ""}`,
  );
  return {
    url,
    request: new Request(url.toString()),
  } as unknown as Parameters<typeof resurfaceGET>[0];
}

describe("cross-library /api/quotes proxy route", () => {
  it("validates query params and forwards search requests to the engine", async () => {
    mockedEngine.mockReset();

    expect((await GET(makeSearchEvent("read_id=0"))).status).toBe(400);
    expect((await GET(makeSearchEvent("limit=500"))).status).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();

    mockedEngine.mockResolvedValueOnce({
      quotes: [
        {
          id: 5,
          read_id: 2,
          quote_text: "Only in silence the word.",
          location_type: "chapter",
          location_value: "1",
          note: "Earthsea opening",
          created_at: "2026-04-01 12:00:00",
          updated_at: "2026-04-01 12:00:00",
          book_title: "A Wizard of Earthsea",
          book_author: "Ursula K. Le Guin",
        },
      ],
      total: 1,
    });

    const res = await GET(makeSearchEvent("q=silence&read_id=2&limit=25"));
    expect(res.status).toBe(200);
    expect(await res.json()).toMatchObject({ total: 1 });
    expect(mockedEngine).toHaveBeenCalledWith(
      "/api/quotes?q=silence&read_id=2&limit=25",
    );
  });

  it("validates exclude_id and mark_surfaced and forwards /api/quotes/resurface", async () => {
    mockedEngine.mockReset();

    expect((await resurfaceGET(makeResurfaceEvent("exclude_id=0"))).status).toBe(400);
    expect((await resurfaceGET(makeResurfaceEvent("exclude_id=abc"))).status).toBe(400);
    expect((await resurfaceGET(makeResurfaceEvent("mark_surfaced=maybe"))).status).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();

    mockedEngine.mockResolvedValueOnce({ quote: null, total: 0 });
    const emptyRes = await resurfaceGET(makeResurfaceEvent());
    expect(emptyRes.status).toBe(200);
    expect(await emptyRes.json()).toEqual({ quote: null, total: 0 });
    expect(mockedEngine).toHaveBeenCalledWith("/api/quotes/resurface");

    mockedEngine.mockResolvedValueOnce({
      quote: {
        id: 8,
        read_id: 2,
        quote_text: "Only in silence the word.",
        location_type: "chapter",
        location_value: "1",
        note: "Earthsea opening",
        created_at: "2026-04-01 12:00:00",
        updated_at: "2026-04-01 12:00:00",
        last_surfaced_at: "2026-04-02 09:00:00",
        book_title: "A Wizard of Earthsea",
        book_author: "Ursula K. Le Guin",
      },
      total: 3,
    });

    const nextRes = await resurfaceGET(
      makeResurfaceEvent("exclude_id=5&mark_surfaced=1"),
    );
    expect(nextRes.status).toBe(200);
    expect(await nextRes.json()).toMatchObject({
      total: 3,
      quote: { id: 8, book_title: "A Wizard of Earthsea" },
    });
    expect(mockedEngine).toHaveBeenLastCalledWith(
      "/api/quotes/resurface?exclude_id=5&mark_surfaced=true",
    );
  });
});
