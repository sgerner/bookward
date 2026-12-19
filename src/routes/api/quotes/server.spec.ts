import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { engine } from "#lib/server/engine.js";
import { GET } from "./+server";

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
});
