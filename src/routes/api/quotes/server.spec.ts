import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { engine } from "#lib/server/engine.js";
import { GET } from "./+server";
import {
  GET as resurfaceGET,
  POST as resurfacePOST,
} from "./resurface/+server";
import { GET as tagsGET } from "./tags/+server";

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

function makeResurfaceGetEvent(queryString = "") {
  const url = new URL(
    `http://bookward.test/api/quotes/resurface${queryString ? `?${queryString}` : ""}`,
  );
  return {
    url,
    request: new Request(url.toString()),
  } as unknown as Parameters<typeof resurfaceGET>[0];
}

function makeResurfacePostEvent(body?: string) {
  const url = new URL("http://bookward.test/api/quotes/resurface");
  return {
    url,
    request: new Request(url.toString(), {
      method: "POST",
      headers: body !== undefined ? { "content-type": "application/json" } : undefined,
      body,
    }),
  } as unknown as Parameters<typeof resurfacePOST>[0];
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

  it("keeps GET /api/quotes/resurface read-only and forwards POST for mark-and-advance", async () => {
    mockedEngine.mockReset();

    expect((await resurfaceGET(makeResurfaceGetEvent("exclude_id=0"))).status).toBe(400);
    expect((await resurfaceGET(makeResurfaceGetEvent("exclude_id=abc"))).status).toBe(400);
    expect((await resurfacePOST(makeResurfacePostEvent("{not-json"))).status).toBe(400);
    expect((await resurfacePOST(makeResurfacePostEvent("[]"))).status).toBe(400);
    expect(
      (await resurfacePOST(makeResurfacePostEvent(JSON.stringify({ exclude_id: 0 })))).status,
    ).toBe(400);
    expect(
      (await resurfacePOST(makeResurfacePostEvent(JSON.stringify({ exclude_id: "5" })))).status,
    ).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();

    mockedEngine.mockResolvedValueOnce({ quote: null, total: 0 });
    const emptyRes = await resurfaceGET(makeResurfaceGetEvent());
    expect(emptyRes.status).toBe(200);
    expect(await emptyRes.json()).toEqual({
      quote: null,
      total: 0,
      due_count: 0,
      retired_count: 0,
      mastered_count: 0,
      archived_count: 0,
      is_due: false,
    });
    expect(mockedEngine).toHaveBeenCalledWith("/api/quotes/resurface");

    // GET never forwards mark_surfaced even if a caller passes it
    mockedEngine.mockResolvedValueOnce({ quote: null, total: 0 });
    const previewRes = await resurfaceGET(
      makeResurfaceGetEvent("exclude_id=5&mark_surfaced=true"),
    );
    expect(previewRes.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith("/api/quotes/resurface?exclude_id=5");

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
        last_surfaced_at: "2026-04-02 09:00:00.000000",
        book_title: "A Wizard of Earthsea",
        book_author: "Ursula K. Le Guin",
      },
      total: 3,
    });

    const nextRes = await resurfacePOST(
      makeResurfacePostEvent(JSON.stringify({ exclude_id: 5 })),
    );
    expect(nextRes.status).toBe(200);
    expect(await nextRes.json()).toMatchObject({
      total: 3,
      quote: { id: 8, book_title: "A Wizard of Earthsea" },
    });
    expect(mockedEngine).toHaveBeenLastCalledWith("/api/quotes/resurface", {
      method: "POST",
      body: JSON.stringify({ exclude_id: 5 }),
    });

    // POST with empty body forwards empty JSON object
    mockedEngine.mockResolvedValueOnce({ quote: null, total: 0 });
    const emptyPostRes = await resurfacePOST(makeResurfacePostEvent());
    expect(emptyPostRes.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith("/api/quotes/resurface", {
      method: "POST",
      body: "{}",
    });
  });

  it("forwards tag filtering on GET /api/quotes, GET /api/quotes/tags, and themed resurface", async () => {
    mockedEngine.mockReset();

    expect((await GET(makeSearchEvent(`tag=${"x".repeat(45)}`))).status).toBe(400);
    expect(
      (await resurfaceGET(makeResurfaceGetEvent(`tag=${"x".repeat(45)}`))).status,
    ).toBe(400);
    expect(
      (await resurfacePOST(makeResurfacePostEvent(JSON.stringify({ tag: 123 })))).status,
    ).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();

    mockedEngine.mockResolvedValueOnce({ quotes: [], total: 0 });
    const taggedSearch = await GET(makeSearchEvent("tag=%20Craft%20%20Style%20"));
    expect(taggedSearch.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith("/api/quotes?tag=craft+style");

    mockedEngine.mockResolvedValueOnce({
      tags: [{ tag: "craft", count: 2 }],
      total: 1,
    });
    const tagsRes = await tagsGET({
      url: new URL("http://bookward.test/api/quotes/tags"),
      request: new Request("http://bookward.test/api/quotes/tags"),
    } as unknown as Parameters<typeof tagsGET>[0]);
    expect(tagsRes.status).toBe(200);
    expect(await tagsRes.json()).toEqual({
      tags: [{ tag: "craft", count: 2 }],
      total: 1,
    });
    expect(mockedEngine).toHaveBeenLastCalledWith("/api/quotes/tags");

    mockedEngine.mockResolvedValueOnce({ quote: null, total: 0 });
    const themedPreview = await resurfaceGET(
      makeResurfaceGetEvent("tag=Grief&exclude_id=9"),
    );
    expect(themedPreview.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith(
      "/api/quotes/resurface?exclude_id=9&tag=grief",
    );

    mockedEngine.mockResolvedValueOnce({ quote: null, total: 0 });
    const themedAdvance = await resurfacePOST(
      makeResurfacePostEvent(JSON.stringify({ exclude_id: 9, tag: "  Grief  " })),
    );
    expect(themedAdvance.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith("/api/quotes/resurface", {
      method: "POST",
      body: JSON.stringify({ exclude_id: 9, tag: "grief" }),
    });
  });

  it("validates and forwards review_state filter and spaced-repetition feedback actions", async () => {
    mockedEngine.mockReset();

    expect((await GET(makeSearchEvent("review_state=bogus"))).status).toBe(400);
    expect(
      (await resurfacePOST(makeResurfacePostEvent(JSON.stringify({ quote_id: 5 })))).status,
    ).toBe(400);
    expect(
      (await resurfacePOST(makeResurfacePostEvent(JSON.stringify({ action: "soon" })))).status,
    ).toBe(400);
    expect(
      (
        await resurfacePOST(
          makeResurfacePostEvent(JSON.stringify({ quote_id: 5, action: "bogus" })),
        )
      ).status,
    ).toBe(400);
    expect(mockedEngine).not.toHaveBeenCalled();

    mockedEngine.mockResolvedValueOnce({ quotes: [], total: 0 });
    const filteredRes = await GET(makeSearchEvent("review_state=Archived"));
    expect(filteredRes.status).toBe(200);
    expect(mockedEngine).toHaveBeenLastCalledWith("/api/quotes?review_state=archived");

    mockedEngine.mockResolvedValueOnce({
      quote: null,
      total: 0,
      due_count: 0,
      retired_count: 1,
      mastered_count: 1,
      archived_count: 0,
      is_due: false,
      reviewed_quote: { id: 5, review_state: "mastered" },
    });
    const reviewRes = await resurfacePOST(
      makeResurfacePostEvent(
        JSON.stringify({ quote_id: 5, action: "Master", tag: "Craft" }),
      ),
    );
    expect(reviewRes.status).toBe(200);
    expect(await reviewRes.json()).toMatchObject({
      total: 0,
      due_count: 0,
      mastered_count: 1,
      retired_count: 1,
      is_due: false,
      reviewed_quote: { id: 5, review_state: "mastered" },
    });
    expect(mockedEngine).toHaveBeenLastCalledWith("/api/quotes/resurface", {
      method: "POST",
      body: JSON.stringify({ tag: "craft", quote_id: 5, action: "master" }),
    });

    expect(
      (
        await resurfacePOST(
          makeResurfacePostEvent(
            JSON.stringify({ quote_id: 5, action: "later", review_count: -1 }),
          ),
        )
      ).status,
    ).toBe(400);
    mockedEngine.mockResolvedValueOnce({
      quote: null,
      total: 1,
      next_due_at: "2026-05-02 10:00:00.000000",
    });
    const countedRes = await resurfacePOST(
      makeResurfacePostEvent(
        JSON.stringify({ quote_id: 5, action: "later", review_count: 2 }),
      ),
    );
    expect(await countedRes.json()).toMatchObject({
      next_due_at: "2026-05-02 10:00:00.000000",
    });
    expect(mockedEngine).toHaveBeenLastCalledWith("/api/quotes/resurface", {
      method: "POST",
      body: JSON.stringify({ quote_id: 5, action: "later", review_count: 2 }),
    });
  });
});
