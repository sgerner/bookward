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

vi.mock("#lib/server/engine.js", async (importOriginal) => ({
  ...await importOriginal<typeof import("#lib/server/engine.js")>(),
  engineWithHeaders: engineWithHeadersMock,
}));

import { GET } from "./recommendations/+server";

afterEach(() => vi.clearAllMocks());

const PAGE_BOOK_KEYS = [
  "acquired_at",
  "acquisition_source",
  "active_loan",
  "audio_minutes",
  "author",
  "awards",
  "book_format",
  "call_number",
  "companion_links",
  "components",
  "content_warnings",
  "copies",
  "copy_condition",
  "copy_count",
  "country",
  "cover_url",
  "ddc",
  "deaccessioned_at",
  "disposal_proceeds",
  "disposition_status",
  "explanation",
  "first_publication_year",
  "genre_groups",
  "genres",
  "id",
  "imprint",
  "inventory_status",
  "is_standalone",
  "known_author",
  "last_verified_at",
  "lcc",
  "matched_content_warnings",
  "matched_personal_labels",
  "metadata_confidence",
  "moods",
  "narrator",
  "note",
  "opening_sentence",
  "original_language",
  "owned",
  "pace",
  "page_count",
  "preview_url",
  "published_kind",
  "published_on",
  "publisher",
  "purchase_price",
  "quality_status",
  "reason",
  "recommendation_run_id",
  "recommended_by",
  "replacement_value",
  "score",
  "series_context",
  "series_continuation",
  "series_label",
  "series_name",
  "series_volume",
  "setting_periods",
  "setting_places",
  "shelf_location",
  "source_enabled",
  "source_id",
  "source_name",
  "source_url",
  "status",
  "synopsis",
  "tags",
  "title",
  "translator",
  "work_ddc",
  "work_lcc",
];

describe("recommendations endpoint", () => {
  it("loads the exact requested page without lookahead and maps explicit UI fields for the browser", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [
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
          recommendation_run_id: "run-page-2",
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
      headers: new Headers({
        "x-bookward-has-more": "false",
        "x-bookward-recommendation-run": "run-page-2",
      }),
    });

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
    expect(response.headers.get("X-Bookward-Has-More")).toBe("false");
    expect(response.headers.get("X-Bookward-Recommendation-Run")).toBe("run-page-2");
    expect(Object.keys(payload.items[0]).sort()).toEqual(
      [...PAGE_BOOK_KEYS, "isbn10", "isbn13"].sort(),
    );
    expect(payload).toEqual({
      items: [
        {
          id: 7,
          recommendation_run_id: "run-page-2",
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
          first_publication_year: null,
          page_count: null,
          genres: ["Fantasy"],
          genre_groups: [],
          series_label: null,
          series_name: null,
          series_volume: null,
          is_standalone: true,
          series_continuation: false,
          series_context: null,
          known_author: false,
          score: 91,
          metadata_confidence: null,
          synopsis: "A description",
          explanation: ["A good match"],
          reason: "A good match",
          status: "recommended",
          isbn13: "9780000000007",
          isbn10: "0000000007",
          note: "",
          content_warnings: null,
          matched_content_warnings: [],
          matched_personal_labels: [],
          tags: [],
          owned: false,
          book_format: null,
          audio_minutes: null,
          narrator: null,
          translator: null,
          original_language: null,
          country: null,
          publisher: null,
          imprint: null,
          setting_places: [],
          setting_periods: [],
          opening_sentence: null,
          preview_url: null,
          shelf_location: null,
          work_ddc: null,
          work_lcc: null,
          ddc: null,
          lcc: null,
          call_number: null,
          acquisition_source: null,
          acquired_at: null,
          purchase_price: null,
          replacement_value: null,
          copy_condition: null,
          inventory_status: null,
          last_verified_at: null,
          disposition_status: null,
          deaccessioned_at: null,
          disposal_proceeds: null,
          recommended_by: null,
          moods: [],
          pace: null,
          active_loan: null,
          awards: [],
          companion_links: [],
          components: [],
          copies: [],
          copy_count: 0,
        },
      ],
      has_more: false,
      recommendation_run_id: "run-page-2",
    });
  });

  it("forwards publisher and imprint filter query parameters to the engine", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [
        {
          ...recommendation(99),
          status: "recommended",
          publisher: "Fitzcarraldo Editions",
          imprint: "Fitzcarraldo Essays",
        },
      ],
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });

    const response = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&publisher=Fitzcarraldo&imprint=Essays",
      ),
    } as never);
    expect(response.status).toBe(200);
    const [calledPath] = engineWithHeadersMock.mock.calls[0];
    expect(calledPath).toContain("publisher=Fitzcarraldo");
    expect(calledPath).toContain("imprint=Essays");
    const payload = await response.json();
    expect(payload.items[0].publisher).toBe("Fitzcarraldo Editions");
    expect(payload.items[0].imprint).toBe("Fitzcarraldo Essays");
  });

  it("sanitizes non-HTTP URLs and joins multiple explanation items", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [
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
      ],
      headers: new Headers({
        "x-bookward-has-more": "false",
        "x-bookward-recommendation-run": "run-abcd1234",
      }),
    });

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
      first_publication_year: null,
      page_count: null,
      genres: ["Mystery"],
      genre_groups: [],
      series_label: null,
      series_name: null,
      series_volume: null,
      is_standalone: true,
      series_continuation: false,
      series_context: null,
      known_author: false,
      score: 77,
      metadata_confidence: 0.52,
      synopsis: "Summary text",
      explanation: ["Similar to a 5-star read", "Trusted source"],
      reason: "Similar to a 5-star read · Trusted source",
      status: "recommended",
      note: "",
      content_warnings: null,
      matched_content_warnings: [],
      matched_personal_labels: [],
      tags: [],
      owned: false,
      book_format: null,
      audio_minutes: null,
      narrator: null,
      translator: null,
      original_language: null,
      country: null,
      publisher: null,
      imprint: null,
      setting_places: [],
      setting_periods: [],
      opening_sentence: null,
      preview_url: null,
      shelf_location: null,
      work_ddc: null,
      work_lcc: null,
      ddc: null,
      lcc: null,
      call_number: null,
      acquisition_source: null,
      acquired_at: null,
      purchase_price: null,
      replacement_value: null,
      copy_condition: null,
      inventory_status: null,
      last_verified_at: null,
      disposition_status: null,
      deaccessioned_at: null,
      disposal_proceeds: null,
          recommended_by: null,
          moods: [],
          pace: null,
      active_loan: null,
      awards: [],
      companion_links: [],
      components: [],
      copies: [],
      copy_count: 0,
    });
  });

  it("forwards award and honor_level filters and rejects invalid honor_level", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [],
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });

    const okRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&award=Hugo&honor_level=winner",
      ),
    } as never);
    expect(okRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0&award=Hugo&honor_level=winner",
    );

    const badRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&honor_level=gold",
      ),
    } as never);
    expect(badRes.status).toBe(400);
  });

  it("rejects oversized browser pages before contacting the engine", async () => {
    const response = await GET({
      url: new URL("http://bookward.test/api/recommendations?limit=25"),
    } as never);

    expect(response.status).toBe(400);
    expect(engineWithHeadersMock).not.toHaveBeenCalled();
  });

  it("maps shortlist books without reading-progress fields or run headers", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [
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
      ],
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });

    const response = await GET({
      url: new URL("http://bookward.test/api/recommendations?status=saved"),
      cookies: { get: vi.fn() },
    } as never);

    expect(response.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenCalledWith(
      "/api/recommendations?status=saved&limit=8&offset=0",
    );
    expect(response.headers.get("X-Bookward-Recommendation-Run")).toBeNull();
    const payload = await response.json();
    expect(payload.recommendation_run_id).toBe("");
    expect(payload.items).toEqual([
      expect.objectContaining({ id: 8, status: "saved", recommendation_run_id: "" }),
      expect.objectContaining({ id: 9, status: "imported", recommendation_run_id: "" }),
    ]);
  });

  it("allows filtering shortlist books by status=imported", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [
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
      ],
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });

    const response = await GET({
      url: new URL("http://bookward.test/api/recommendations?status=imported&limit=8&offset=0"),
    } as never);

    expect(response.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenCalledWith(
      "/api/recommendations?status=imported&limit=8&offset=0",
    );
    expect(response.headers.get("X-Bookward-Recommendation-Run")).toBeNull();
    expect((await response.json()).items).toEqual([
      expect.objectContaining({ id: 9, status: "imported", recommendation_run_id: "" }),
    ]);
  });

  it("allows the browser to request the past decisions archive with exact limit", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [],
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });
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
    engineWithHeadersMock.mockResolvedValue({
      data: Array.from({ length: 24 }, (_, index) => recommendation(index + 1)),
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });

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
    expect(payload.items).toHaveLength(24);
    expect(payload.has_more).toBe(false);
  });

  it("reports another page when X-Bookward-Has-More is true without requesting an extra row", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: Array.from({ length: 24 }, (_, index) => recommendation(index + 1)),
      headers: new Headers({ "x-bookward-has-more": "true" }),
    });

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
    expect(payload.items).toHaveLength(24);
    expect(payload.items.map((item: { id: number }) => item.id)).toEqual(
      Array.from({ length: 24 }, (_, index) => index + 1),
    );
    expect(payload.has_more).toBe(true);
  });

  it("defensively trims items to limit if an upstream response returns extra rows", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: Array.from({ length: 25 }, (_, index) => recommendation(index + 1)),
      headers: new Headers({ "x-bookward-has-more": "true" }),
    });

    const response = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=decisions&limit=24&offset=0",
      ),
    } as never);
    const payload = await response.json();

    expect(response.status).toBe(200);
    expect(payload.items).toHaveLength(24);
    expect(payload.items.map((item: { id: number }) => item.id)).toEqual(
      Array.from({ length: 24 }, (_, index) => index + 1),
    );
    expect(payload.has_more).toBe(true);
  });

  it("falls back to page-size comparison when X-Bookward-Has-More header is absent", async () => {
    engineWithHeadersMock.mockResolvedValueOnce({
      data: Array.from({ length: 8 }, (_, index) => recommendation(index + 1)),
      headers: new Headers(),
    });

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

    engineWithHeadersMock.mockResolvedValueOnce({
      data: Array.from({ length: 3 }, (_, index) => recommendation(index + 1)),
      headers: new Headers(),
    });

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

  it("forwards valid seed_run_id to the engine and rejects malformed seed_run_id", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [],
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });

    const okResponse = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=24&seed_run_id=run-root-1234",
      ),
    } as never);
    expect(okResponse.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=24&seed_run_id=run-root-1234",
    );

    engineWithHeadersMock.mockClear();
    const badResponse = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=24&seed_run_id=bad",
      ),
    } as never);
    expect(badResponse.status).toBe(400);
    expect(engineWithHeadersMock).not.toHaveBeenCalled();
  });

  it("maps maybe_later slice items and preserves source_enabled flags", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [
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
      ],
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });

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
    expect(payload.has_more).toBe(false);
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
    engineWithHeadersMock.mockResolvedValue({
      data: [recommendation(35)],
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });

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

  it("scopes recommendation_run_id strictly to eligible recommended rows on mixed pages and omits it when no eligible exposures exist", async () => {
    engineWithHeadersMock.mockResolvedValueOnce({
      data: [
        { ...recommendation(1), status: "saved", recommendation_run_id: "run-mixed-1" },
        { ...recommendation(2), status: "recommended", recommendation_run_id: "" },
        { ...recommendation(3), status: "imported", recommendation_run_id: "run-mixed-1" },
      ],
      headers: new Headers({
        "x-bookward-has-more": "true",
        "x-bookward-recommendation-run": "run-mixed-1",
      }),
    });

    const mixedRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=all&limit=3&offset=0&seed_run_id=run-ssr-root",
      ),
    } as never);
    const mixedPayload = await mixedRes.json();

    expect(mixedRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=all&limit=3&offset=0&seed_run_id=run-ssr-root",
    );
    expect(mixedRes.headers.get("X-Bookward-Has-More")).toBe("true");
    expect(mixedRes.headers.get("X-Bookward-Recommendation-Run")).toBe("run-mixed-1");
    expect(mixedPayload.has_more).toBe(true);
    expect(mixedPayload.recommendation_run_id).toBe("run-mixed-1");
    expect(mixedPayload.items.map((item: { id: number; status: string; recommendation_run_id: string }) => ({
      id: item.id,
      status: item.status,
      recommendation_run_id: item.recommendation_run_id,
    }))).toEqual([
      { id: 1, status: "saved", recommendation_run_id: "run-mixed-1" },
      { id: 2, status: "recommended", recommendation_run_id: "run-mixed-1" },
      { id: 3, status: "imported", recommendation_run_id: "run-mixed-1" },
    ]);

    // Tail page without eligible exposures (even if an upstream header were present) omits page-level run ID and header,
    // while preserving per-item provenance hydrated on saved/imported items.
    engineWithHeadersMock.mockResolvedValueOnce({
      data: [
        { ...recommendation(4), status: "saved", recommendation_run_id: "run-saved-origin" },
        { ...recommendation(5), status: "imported", recommendation_run_id: "" },
      ],
      headers: new Headers({
        "x-bookward-has-more": "false",
        "x-bookward-recommendation-run": "run-bogus-1",
      }),
    });

    const tailRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=all&limit=2&offset=3&seed_run_id=run-ssr-root",
      ),
    } as never);
    const tailPayload = await tailRes.json();

    expect(tailRes.status).toBe(200);
    expect(tailRes.headers.get("X-Bookward-Has-More")).toBe("false");
    expect(tailRes.headers.get("X-Bookward-Recommendation-Run")).toBeNull();
    expect(tailPayload.has_more).toBe(false);
    expect(tailPayload.recommendation_run_id).toBe("");
    expect(tailPayload.items.map((item: { recommendation_run_id: string }) => item.recommendation_run_id)).toEqual([
      "run-saved-origin",
      "",
    ]);
  });

  it("handles a Discover continuation terminal page that exactly fills the limit", async () => {
    engineWithHeadersMock.mockResolvedValueOnce({
      data: Array.from({ length: 8 }, (_, idx) => ({
        ...recommendation(25 + idx),
        status: "recommended",
        recommendation_run_id: "run-cont-terminal",
      })),
      headers: new Headers({
        "x-bookward-has-more": "false",
        "x-bookward-recommendation-run": "run-cont-terminal",
      }),
    });

    const response = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=24&seed_run_id=run-ssr-root",
      ),
    } as never);
    const payload = await response.json();

    expect(response.status).toBe(200);
    expect(response.headers.get("X-Bookward-Has-More")).toBe("false");
    expect(response.headers.get("X-Bookward-Recommendation-Run")).toBe(
      "run-cont-terminal",
    );
    expect(payload.items).toHaveLength(8);
    expect(payload.has_more).toBe(false);
    expect(payload.recommendation_run_id).toBe("run-cont-terminal");
    expect(
      payload.items.every(
        (item: { recommendation_run_id: string }) =>
          item.recommendation_run_id === "run-cont-terminal",
      ),
    ).toBe(true);
  });

  it("maps stateless series_label and strips raw series: tags from genres without guessing unnumbered order", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [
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
      ],
      headers: new Headers({
        "x-bookward-has-more": "false",
        "x-bookward-recommendation-run": "run-series",
      }),
    });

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

  it("forwards positive integer source_id to the engine and rejects invalid source_id values with 400", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [
        {
          ...recommendation(51),
          status: "recommended",
          source_id: 7,
          source_name: "Tor.com",
        },
      ],
      headers: new Headers({
        "x-bookward-has-more": "true",
        "x-bookward-recommendation-run": "run-source-7",
      }),
    });

    const validResponse = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&source_id=7",
      ),
    } as never);
    const validPayload = await validResponse.json();

    expect(validResponse.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0&source_id=7",
    );
    expect(validResponse.headers.get("X-Bookward-Has-More")).toBe("true");
    expect(validResponse.headers.get("X-Bookward-Recommendation-Run")).toBe(
      "run-source-7",
    );
    expect(validPayload.items).toEqual([
      expect.objectContaining({
        id: 51,
        source_id: 7,
        source_name: "Tor.com",
      }),
    ]);

    engineWithHeadersMock.mockClear();

    for (const badValue of ["0", "-1", "abc", "1.5", "", "07", "99999999999999999999"]) {
      const badResponse = await GET({
        url: new URL(
          `http://bookward.test/api/recommendations?status=recommended&source_id=${encodeURIComponent(badValue)}`,
        ),
      } as never);
      expect(badResponse.status).toBe(400);
      expect(engineWithHeadersMock).not.toHaveBeenCalled();
    }
  });

  it("forwards valid series_mode filters, omits default all, and rejects invalid values with 400", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [
        {
          ...recommendation(61),
          status: "recommended",
          title: "Dune Messiah (Dune, #2)",
          author: "Frank Herbert",
          series_label: "Dune #2",
          series_name: "Dune",
          series_volume: "2",
          is_standalone: false,
          series_continuation: true,
          series_context: "Continues Dune (read #1)",
        },
      ],
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });

    const startedRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&series_mode=started_series",
      ),
    } as never);
    expect(startedRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0&series_mode=started_series",
    );
    const startedPayload = await startedRes.json();
    expect(startedPayload.items[0]).toEqual(
      expect.objectContaining({
        id: 61,
        series_label: "Dune #2",
        series_name: "Dune",
        series_volume: "2",
        is_standalone: false,
        series_continuation: true,
        series_context: "Continues Dune (read #1)",
      }),
    );

    const standaloneRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=saved&limit=8&offset=0&series_mode=standalone",
      ),
    } as never);
    expect(standaloneRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=saved&limit=8&offset=0&series_mode=standalone",
    );

    const starterRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&series_mode=series_starter",
      ),
    } as never);
    expect(starterRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0&series_mode=series_starter",
    );

    const allRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&series_mode=all",
      ),
    } as never);
    expect(allRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0",
    );

    engineWithHeadersMock.mockClear();
    const invalidRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&series_mode=trilogy",
      ),
    } as never);
    expect(invalidRes.status).toBe(400);
    expect(engineWithHeadersMock).not.toHaveBeenCalled();
  });

  it("forwards valid author_familiarity filters, omits default all, maps known_author, and rejects invalid values with 400", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [
        {
          ...recommendation(72),
          status: "recommended",
          title: "The Mercy of Gods",
          author: "James S. A. Corey",
          known_author: true,
        },
      ],
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });

    const readRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&author_familiarity=read_authors",
      ),
    } as never);
    expect(readRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0&author_familiarity=read_authors",
    );
    const readPayload = await readRes.json();
    expect(readPayload.items[0]).toEqual(
      expect.objectContaining({
        id: 72,
        known_author: true,
      }),
    );

    const newRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=saved&limit=8&offset=0&author_familiarity=new_authors",
      ),
    } as never);
    expect(newRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=saved&limit=8&offset=0&author_familiarity=new_authors",
    );

    const followedRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&author_familiarity=followed_authors",
      ),
    } as never);
    expect(followedRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0&author_familiarity=followed_authors",
    );

    const allRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&author_familiarity=all",
      ),
    } as never);
    expect(allRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0",
    );

    engineWithHeadersMock.mockClear();
    const invalidRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&author_familiarity=favorites",
      ),
    } as never);
    expect(invalidRes.status).toBe(400);
    expect(engineWithHeadersMock).not.toHaveBeenCalled();
  });

  it("forwards valid country_familiarity filters, omits default all, and rejects invalid values with 400", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [
        {
          ...recommendation(73),
          status: "recommended",
          title: "The Memory Police",
          author: "Yoko Ogawa",
          country: "Japan",
        },
      ],
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });

    const newRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&country_familiarity=new_countries",
      ),
    } as never);
    expect(newRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0&country_familiarity=new_countries",
    );

    const readRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=saved&limit=8&offset=0&country_familiarity=read_countries",
      ),
    } as never);
    expect(readRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=saved&limit=8&offset=0&country_familiarity=read_countries",
    );

    const allRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&country_familiarity=all",
      ),
    } as never);
    expect(allRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0",
    );

    engineWithHeadersMock.mockClear();
    const invalidRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&country_familiarity=unknown_mode",
      ),
    } as never);
    expect(invalidRes.status).toBe(400);
    expect(engineWithHeadersMock).not.toHaveBeenCalled();
  });
  it("forwards valid release_status filters, omits default all, and rejects invalid values with 400", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [
        {
          ...recommendation(71),
          status: "recommended",
          title: "The Last Contract of Isako",
          author: "Fonda Lee",
          release_date: "2027-01-13",
          date_kind: "demo",
        },
      ],
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });

    const upcomingRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&release_status=upcoming",
      ),
    } as never);
    expect(upcomingRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0&release_status=upcoming",
    );

    const publishedRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=saved&limit=8&offset=0&release_status=published",
      ),
    } as never);
    expect(publishedRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=saved&limit=8&offset=0&release_status=published",
    );

    const allRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&release_status=all",
      ),
    } as never);
    expect(allRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0",
    );

    engineWithHeadersMock.mockClear();
    const invalidRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&release_status=forthcoming",
      ),
    } as never);
    expect(invalidRes.status).toBe(400);
    expect(engineWithHeadersMock).not.toHaveBeenCalled();
  });

  it("forwards setting_place and setting_period filters and projects normalized setting facets", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [
        {
          ...recommendation(82),
          status: "recommended",
          title: "Pachinko",
          author: "Min Jin Lee",
          setting_places: ["Korea", " Japan ", "korea"],
          setting_periods: ["20th century", "1910-1989"],
        },
      ],
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });

    const response = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&setting_place=Korea&setting_period=20th+century",
      ),
    } as never);
    const payload = await response.json();

    expect(response.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0&setting_place=Korea&setting_period=20th+century",
    );
    expect(payload.items[0].setting_places).toEqual(["Korea", "Japan"]);
    expect(payload.items[0].setting_periods).toEqual(["20th century", "1910-1989"]);
  });

  it("forwards repeatable mood, pace, and mood_strictness params and rejects unknown slugs with 400", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [
        {
          ...recommendation(91),
          status: "recommended",
          moods: ["dark", "mysterious"],
          pace: "slow",
        },
      ],
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });

    const response = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&mood=Tense&mood=dark&mood=dark&pace=Slow&mood_strictness=balanced",
      ),
    } as never);
    expect(response.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=recommended&limit=8&offset=0&mood=dark&mood=tense&pace=slow&mood_strictness=balanced",
    );

    engineWithHeadersMock.mockClear();
    const badMoodRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&mood=dark&mood=bogus",
      ),
    } as never);
    expect(badMoodRes.status).toBe(400);
    expect(engineWithHeadersMock).not.toHaveBeenCalled();

    const badPaceRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&pace=ludicrous",
      ),
    } as never);
    expect(badPaceRes.status).toBe(400);
    expect(engineWithHeadersMock).not.toHaveBeenCalled();

    const badStrictnessRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=recommended&mood=dark&mood_strictness=fuzzy",
      ),
    } as never);
    expect(badStrictnessRes.status).toBe(400);
    expect(engineWithHeadersMock).not.toHaveBeenCalled();
  });

  it("forwards valid challenge param, rejects invalid challenge with 400, and preserves challenge_prompts", async () => {
    engineWithHeadersMock.mockResolvedValue({
      data: [
        {
          ...recommendation(92),
          status: "saved",
          challenge_prompts: [
            {
              challenge_id: 10,
              challenge_title: "2026 Bingo",
              prompt_id: 101,
              prompt_title: "Winter World",
            },
          ],
        },
      ],
      headers: new Headers({ "x-bookward-has-more": "false" }),
    });

    const okRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=saved&limit=24&offset=0&challenge=10",
      ),
    } as never);
    const payload = await okRes.json();

    expect(okRes.status).toBe(200);
    expect(engineWithHeadersMock).toHaveBeenLastCalledWith(
      "/api/recommendations?status=saved&limit=24&offset=0&challenge=10",
    );
    expect(payload.items[0].challenge_prompts).toEqual([
      {
        challenge_id: 10,
        challenge_title: "2026 Bingo",
        prompt_id: 101,
        prompt_title: "Winter World",
      },
    ]);

    engineWithHeadersMock.mockClear();
    const badRes = await GET({
      url: new URL(
        "http://bookward.test/api/recommendations?status=saved&challenge=bogus",
      ),
    } as never);
    expect(badRes.status).toBe(400);
    expect(engineWithHeadersMock).not.toHaveBeenCalled();
  });
});
