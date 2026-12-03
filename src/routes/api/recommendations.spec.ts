import { afterEach, describe, expect, it, vi } from "vitest";

const { engineWithHeadersMock } = vi.hoisted(() => ({
  engineWithHeadersMock: vi.fn(),
}));

const recommendation = (id: number) => ({
  id,
  title: `Book ${id}`,
  author: "A Writer",
  description: "",
  cover_url: "",
  source_url: "",
  release_date: null,
  date_kind: "unknown",
  genres: [],
  score: 80,
  explanation: [],
  status: "rejected",
  source_name: "A source",
});

const enginePage = (
  data: unknown[],
  hasMore: boolean | string | null = false,
  runId?: string,
) => {
  const headers = new Headers();
  if (hasMore !== null) {
    headers.set(
      "x-bookward-has-more",
      typeof hasMore === "string" ? hasMore : String(hasMore),
    );
  }
  if (runId) {
    headers.set("x-bookward-recommendation-run", runId);
  }
  return { data, headers };
};

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...await importOriginal<typeof import("#lib/server/engine.js")>(),
  engineWithHeaders: engineWithHeadersMock,
}));

import { GET } from "./recommendations/+server";

afterEach(() => vi.clearAllMocks());

const PAGE_BOOK_KEYS = [
  "author",
  "cover_url",
  "explanation",
  "genres",
  "id",
  "metadata_confidence",
  "published_kind",
  "published_on",
  "quality_status",
  "reason",
  "recommendation_run_id",
  "score",
  "series_label",
  "source_enabled",
  "source_id",
  "source_name",
  "source_url",
  "status",
  "synopsis",
  "title",
];

describe("recommendations endpoint", () => {
  it("loads the exact requested page limit without lookahead and maps the response for the browser", async () => {
    engineWithHeadersMock.mockResolvedValue(
      enginePage(
        [
          {
            id: 7,
            title: "A Book",
            author: "A Writer",
            description: "A description",
            cover_url: "https://covers.example/book.jpg",
            source_url: "https://books.example/book",
            source_id: 3,
            release_date: "2026-10-01",
            date_kind: "day",
            genres: ["Fantasy"],
            score: 91,
            explanation: ["A good match"],
            status: "recommended",
            normalized_key: "a-book::a-writer",
            created_at: "2026-09-01 00:00:00",
            updated_at: "2026-09-02 00:00:00",
            isbn13: "9780000000007",
            isbn10: "0000000007",
            score_batch_id: "batch-7",
            source_name: "A source",
            quality_work_id: "/works/OL7W",
            quality_provider: "openlibrary",
            quality_isbn13: "9780000000007",
            quality_isbn10: "0000000007",
          },
        ],
        false,
      ),
    );

    const response = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=2&offset=4",
      ),
    } as never);
    const payload = await response.json();

    expect(response.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenCalledWith(
      "/api/recommendations?status=recommended&limit=2&offset=4",
    );
    expect(Object.keys(payload.items[0]).sort()).toEqual(PAGE_BOOK_KEYS);
    expect(payload).toEqual({
      items: [
        {
          id: 7,
          recommendation_run_id: "",
          title: "A Book",
          author: "A Writer",
          cover_url: "https://covers.example/book.jpg",
          source_url: "https://books.example/book",
          source_id: 3,
          source_name: "A source",
          source_enabled: true,
          quality_status: null,
          published_on: "2026-10-01",
          published_kind: "day",
          genres: ["Fantasy"],
          series_label: null,
          score: 91,
          metadata_confidence: null,
          synopsis: "A description",
          explanation: ["A good match"],
          reason: "A good match",
          status: "recommended",
        },
      ],
      has_more: false,
      recommendation_run_id: "",
    });
  });

  it("sanitizes non-HTTP URLs and joins multiple explanation items", async () => {
    engineWithHeadersMock.mockResolvedValue(
      enginePage([
        {
          id: 11,
          recommendation_run_id: "run-abcd1234",
          title: "Unsafe Link Book",
          author: "A Writer",
          description: "Summary text",
          cover_url: "javascript:alert(1)",
          source_url: "ftp://files.example/book",
          release_date: null,
          date_kind: "unknown",
          genres: ["Mystery"],
          score: 77,
          metadata_confidence: 0.52,
          explanation: ["Similar to a 5-star read", "Trusted source"],
          status: "recommended",
          source_name: "A source",
        },
      ]),
    );

    const response = await GET({
      url: new URL("http://bookward.test/api/recommendations?status=recommended&limit=1"),
    } as never);
    const payload = await response.json();

    expect(response.status).toBe(200);
    expect(Object.keys(payload.items[0]).sort()).toEqual(PAGE_BOOK_KEYS);
    expect(payload.items[0]).toEqual({
      id: 11,
      recommendation_run_id: "run-abcd1234",
      title: "Unsafe Link Book",
      author: "A Writer",
      cover_url: "",
      source_url: "",
      source_id: null,
      source_name: "A source",
      source_enabled: true,
      quality_status: null,
      published_on: null,
      published_kind: "unknown",
      genres: ["Mystery"],
      series_label: null,
      score: 77,
      metadata_confidence: 0.52,
      synopsis: "Summary text",
      explanation: ["Similar to a 5-star read", "Trusted source"],
      reason: "Similar to a 5-star read · Trusted source",
      status: "recommended",
    });
  });

  it("rejects oversized browser pages before contacting the engine", async () => {
    const response = await GET({
      url: new URL("http://bookward.test/api/recommendations?limit=25"),
    } as never);

    expect(response.status).toBe(400);
    expect(engineWithHeadersMock).not.toHaveBeenCalled();
  });

  it("maps shortlist books without reading-progress fields", async () => {
    engineWithHeadersMock.mockResolvedValue(
      enginePage([
        {
          id: 8,
          title: "A Saved Book",
          author: "A Reader",
          description: "",
          cover_url: "",
          source_url: "",
          release_date: null,
          date_kind: "unknown",
          genres: [],
          score: 72,
          explanation: [],
          status: "saved",
          source_name: "A source",
        },
        {
          id: 9,
          title: "An Imported Book",
          author: "A Reader",
          description: "",
          cover_url: "",
          source_url: "",
          release_date: null,
          date_kind: "unknown",
          genres: [],
          score: 70,
          explanation: [],
          status: "imported",
          source_name: "A source",
        },
      ]),
    );

    const response = await GET({
      url: new URL("http://bookward.test/api/recommendations?status=saved"),
      cookies: { get: vi.fn() },
    } as never);

    expect(response.status).toBe(200);
    expect((await response.json()).items).toEqual([
      expect.objectContaining({ id: 8, status: "saved" }),
      expect.objectContaining({ id: 9, status: "imported" }),
    ]);
  });

  it("allows filtering shortlist books by status=imported", async () => {
    engineWithHeadersMock.mockResolvedValue(
      enginePage([
        {
          id: 9,
          title: "An Imported Book",
          author: "A Reader",
          description: "",
          cover_url: "",
          source_url: "",
          release_date: null,
          date_kind: "unknown",
          genres: [],
          score: 70,
          explanation: [],
          status: "imported",
          source_name: "A source",
        },
      ]),
    );

    const response = await GET({
      url: new URL("http://bookward.test/api/recommendations?status=imported&limit=8&offset=0"),
    } as never);

    expect(response.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenCalledWith(
      "/api/recommendations?status=imported&limit=8&offset=0",
    );
    expect((await response.json()).items).toEqual([
      expect.objectContaining({ id: 9, status: "imported" }),
    ]);
  });

  it("allows the browser to request the past decisions archive", async () => {
    engineWithHeadersMock.mockResolvedValue(enginePage([]));
    const response = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=decisions&limit=8&offset=0",
      ),
    } as never);

    expect(response.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenCalledWith(
      "/api/recommendations?status=decisions&limit=8&offset=0",
    );
  });

  it("reports no next page when X-Bookward-Has-More is false on a full page", async () => {
    engineWithHeadersMock.mockResolvedValue(
      enginePage(
        Array.from({ length: 24 }, (_, index) => recommendation(index + 1)),
        "false",
      ),
    );

    const response = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=decisions&limit=24&offset=24",
      ),
    } as never);
    const payload = await response.json();

    expect(response.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenCalledWith(
      "/api/recommendations?status=decisions&limit=24&offset=24",
    );
    expect(response.headers.get("X-Bookward-Has-More")).toBe("false");
    expect(payload.items).toHaveLength(24);
    expect(payload.has_more).toBe(false);
  });

  it("falls back to page-size comparison when X-Bookward-Has-More header is absent", async () => {
    engineWithHeadersMock.mockResolvedValueOnce(
      enginePage(
        Array.from({ length: 8 }, (_, index) => recommendation(index + 1)),
        null,
      ),
    );

    const fullPage = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=24",
      ),
    } as never);
    const fullPayload = await fullPage.json();
    expect(fullPage.status).toBe(200);
    expect(fullPage.headers.get("X-Bookward-Has-More")).toBeNull();
    expect(fullPayload.items).toHaveLength(8);
    expect(fullPayload.has_more).toBe(true);

    engineWithHeadersMock.mockResolvedValueOnce(
      enginePage(
        Array.from({ length: 3 }, (_, index) => recommendation(index + 1)),
        null,
      ),
    );

    const partialPage = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=32",
      ),
    } as never);
    const partialPayload = await partialPage.json();
    expect(partialPage.status).toBe(200);
    expect(partialPage.headers.get("X-Bookward-Has-More")).toBeNull();
    expect(partialPayload.items).toHaveLength(3);
    expect(partialPayload.has_more).toBe(false);
  });

  it("defensively trims upstream items to limit and clears run IDs on non-recommended mixed-page cards", async () => {
    engineWithHeadersMock.mockResolvedValue(
      enginePage(
        [
          {
            ...recommendation(1),
            status: "recommended",
          },
          {
            ...recommendation(2),
            status: "saved",
            recommendation_run_id: "run-mixed-abc",
          },
          {
            ...recommendation(3),
            status: "new",
            recommendation_run_id: "run-mixed-abc",
          },
          {
            ...recommendation(4),
            status: "imported",
            recommendation_run_id: "run-mixed-abc",
          },
          {
            ...recommendation(5),
            status: "recommended",
          },
        ],
        "true",
        "run-mixed-abc",
      ),
    );

    const response = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=all&limit=4&offset=8&seed_run_id=run-root-1234",
      ),
    } as never);
    const payload = await response.json();

    expect(response.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenCalledWith(
      "/api/recommendations?status=all&limit=4&offset=8&seed_run_id=run-root-1234",
    );
    expect(response.headers.get("X-Bookward-Has-More")).toBe("true");
    expect(response.headers.get("X-Bookward-Recommendation-Run")).toBe(
      "run-mixed-abc",
    );
    expect(payload.has_more).toBe(true);
    expect(payload.items).toEqual([
      expect.objectContaining({
        id: 1,
        status: "recommended",
        recommendation_run_id: "run-mixed-abc",
      }),
      expect.objectContaining({
        id: 2,
        status: "saved",
        recommendation_run_id: "",
      }),
      expect.objectContaining({
        id: 3,
        status: "new",
        recommendation_run_id: "",
      }),
      expect.objectContaining({
        id: 4,
        status: "imported",
        recommendation_run_id: "",
      }),
    ]);

    engineWithHeadersMock.mockClear();
    const badSeed = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=24&seed_run_id=short",
      ),
    } as never);
    expect(badSeed.status).toBe(400);
    expect(engineWithHeadersMock).not.toHaveBeenCalled();
  });

  it("reads next-page state from X-Bookward-Has-More without requesting limit + 1", async () => {
    engineWithHeadersMock.mockResolvedValue(
      enginePage(
        Array.from({ length: 8 }, (_, index) => ({
          ...recommendation(index + 1),
          status: "recommended",
        })),
        "true",
      ),
    );

    const response = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=24",
      ),
    } as never);
    const payload = await response.json();

    expect(response.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=24",
    );
    expect(payload.items).toHaveLength(8);
    expect(payload.items.map((item: { id: number }) => item.id)).toEqual(
      Array.from({ length: 8 }, (_, index) => index + 1),
    );
    expect(payload.has_more).toBe(true);
  });

  it("maps maybe_later slice items and preserves source_enabled flags", async () => {
    engineWithHeadersMock.mockResolvedValue(
      enginePage([
        {
          ...recommendation(12),
          status: "maybe_later",
          source_enabled: false,
        },
        {
          ...recommendation(13),
          status: "maybe_later",
          source_enabled: true,
        },
      ]),
    );

    const response = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=maybe_later&limit=24&offset=0",
      ),
    } as never);
    const payload = await response.json();

    expect(response.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenCalledWith(
      "/api/recommendations?status=maybe_later&limit=24&offset=0",
    );
    expect(payload.items).toEqual([
      expect.objectContaining({
        id: 12,
        status: "maybe_later",
        source_enabled: false,
      }),
      expect.objectContaining({
        id: 13,
        status: "maybe_later",
        source_enabled: true,
      }),
    ]);
  });

  it("forwards trimmed search and genre filters across unread and decision statuses", async () => {
    engineWithHeadersMock.mockResolvedValue(enginePage([recommendation(35)]));

    const discoverResponse = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&search=%20quasar%20cipher%20&genre=%20Science%20Fiction%20",
      ),
    } as never);
    expect(discoverResponse.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0&search=quasar+cipher&genre=Science+Fiction",
    );

    const deferredResponse = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=maybe_later&limit=8&offset=8&search=solarpunk",
      ),
    } as never);
    expect(deferredResponse.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=maybe_later&limit=8&offset=8&search=solarpunk",
    );

    const passedResponse = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=rejected&limit=8&offset=0&genre=Mystery&search=%20%20",
      ),
    } as never);
    expect(passedResponse.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=rejected&limit=8&offset=0&genre=Mystery",
    );
  });

  it("rejects oversized search or genre filters before contacting the engine", async () => {
    const longSearch = await GET({
      url: new URL(
        `http://bookward.test/api/recommendations?status=recommended&search=${"a".repeat(201)}`,
      ),
    } as never);
    expect(longSearch.status).toBe(400);

    const longGenre = await GET({
      url: new URL(
        `http://bookward.test/api/recommendations?status=recommended&genre=${"g".repeat(101)}`,
      ),
    } as never);
    expect(longGenre.status).toBe(400);
    expect(engineWithHeadersMock).not.toHaveBeenCalled();
  });

  it("maps stateless series_label and strips raw series: tags from genres without guessing unnumbered order", async () => {
    engineWithHeadersMock.mockResolvedValue(
      enginePage([
        {
          ...recommendation(41),
          status: "recommended",
          title: "Caliban's War (The Expanse, #2)",
          genres: ["Science Fiction", "Space Opera"],
          series_label: "The Expanse #2",
        },
        {
          ...recommendation(42),
          status: "recommended",
          title: "Hell Bent",
          genres: ["Fantasy", "series:alex_stern", "nyt:combined-print=2023-01-29", "Dark Academia"],
        },
        {
          ...recommendation(43),
          status: "recommended",
          title: "Foundation (Foundation, #2)",
          genres: ["Science Fiction"],
        },
      ]),
    );

    const response = await GET({
      url: new URL("http://bookward.test/api/recommendations?status=recommended&limit=8"),
    } as never);
    const payload = await response.json();

    expect(response.status).toBe(200);
    expect(payload.items).toEqual([
      expect.objectContaining({
        id: 41,
        series_label: "The Expanse #2",
        genres: ["Science Fiction", "Space Opera"],
      }),
      expect.objectContaining({
        id: 42,
        series_label: "Alex Stern",
        genres: ["Fantasy", "Dark Academia"],
      }),
      expect.objectContaining({
        id: 43,
        series_label: "Foundation #2",
        genres: ["Science Fiction"],
      }),
    ]);
  });

  it("omits X-Bookward-Recommendation-Run on zero-exposure mixed tail pages and handles exact-limit terminal continuation pages", async () => {
    engineWithHeadersMock.mockResolvedValueOnce(
      enginePage(
        [
          {
            ...recommendation(61),
            status: "saved",
            recommendation_run_id: "run-stale-tail",
          },
          {
            ...recommendation(62),
            status: "new",
            recommendation_run_id: "run-stale-tail",
          },
        ],
        "false",
        "run-stale-tail",
      ),
    );

    const mixedTail = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=all&limit=2&offset=6&seed_run_id=run-root-1234",
      ),
    } as never);
    const mixedTailPayload = await mixedTail.json();

    expect(mixedTail.status).toBe(200);
    expect(mixedTail.headers.get("X-Bookward-Has-More")).toBe("false");
    expect(mixedTail.headers.get("X-Bookward-Recommendation-Run")).toBeNull();
    expect(mixedTailPayload).toEqual({
      items: [
        expect.objectContaining({
          id: 61,
          status: "saved",
          recommendation_run_id: "",
        }),
        expect.objectContaining({
          id: 62,
          status: "new",
          recommendation_run_id: "",
        }),
      ],
      has_more: false,
      recommendation_run_id: "",
    });

    engineWithHeadersMock.mockResolvedValueOnce(
      enginePage(
        Array.from({ length: 8 }, (_, index) => ({
          ...recommendation(71 + index),
          status: "recommended",
          recommendation_run_id: "run-terminal-8",
        })),
        "false",
        "run-terminal-8",
      ),
    );

    const exactTerminal = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=8&seed_run_id=run-root-1234",
      ),
    } as never);
    const exactTerminalPayload = await exactTerminal.json();

    expect(exactTerminal.status).toBe(200);
    expect(exactTerminal.headers.get("X-Bookward-Has-More")).toBe("false");
    expect(exactTerminal.headers.get("X-Bookward-Recommendation-Run")).toBe(
      "run-terminal-8",
    );
    expect(exactTerminalPayload.items).toHaveLength(8);
    expect(exactTerminalPayload.has_more).toBe(false);
    expect(exactTerminalPayload.recommendation_run_id).toBe("run-terminal-8");
  });
});
