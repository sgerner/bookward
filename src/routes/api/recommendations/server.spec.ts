import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engineWithHeaders: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import { engineWithHeaders } from "#lib/server/engine.js";
import { GET } from "./+server";

const mockedEngineWithHeaders = vi.mocked(engineWithHeaders);

function makeEvent(urlStr: string) {
  return {
    url: new URL(urlStr),
    locals: {
      user: {
        id: 1,
        username: "reader",
        role: "admin",
        profile_id: 1,
        profile_name: "Primary",
      },
    },
  } as unknown as Parameters<typeof GET>[0];
}

describe("GET /api/recommendations proxy", () => {
  it("rejects mixing similar_to_list with book similarity seeds with HTTP 400", async () => {
    mockedEngineWithHeaders.mockReset();
    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&similar_to_list=3&similar_to_read=1",
      ),
    );
    expect(response.status).toBe(400);
    const body = await response.json();
    expect(body.message).toMatch(/similar_to_list/i);
    expect(mockedEngineWithHeaders).not.toHaveBeenCalled();
  });

  it("forwards repeated positive and contrastive similarity seeds and parses blend anchor metadata", async () => {
    mockedEngineWithHeaders.mockReset();
    const blendAnchor = {
      entity_type: "blend",
      entity_id: 1,
      title: "Piranesi + 1 more",
      author: "",
      cache_status: "cached",
      positive_anchors: [
        { entity_type: "read", entity_id: 1, title: "Piranesi", author: "Susanna Clarke", cache_status: "cached" },
        { entity_type: "candidate", entity_id: 2, title: "The Starless Sea", author: "Erin Morgenstern", cache_status: "cached" },
      ],
      negative_anchors: [
        { entity_type: "candidate", entity_id: 9, title: "Grimdark Siege", author: "Author X", cache_status: "cached" },
      ],
    };
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [],
      headers: new Headers({
        "X-Bookward-Has-More": "false",
        "X-Bookward-Similar-Anchor": JSON.stringify(blendAnchor),
      }),
    });

    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&similar_to_read=1&similar_to_read=1&similar_to_candidate=2&not_similar_to_candidate=9",
      ),
    );
    expect(response.status).toBe(200);
    const [path] = mockedEngineWithHeaders.mock.calls[0];
    const forwarded = new URL(`http://engine.local${path}`);
    expect(forwarded.searchParams.getAll("similar_to_read")).toEqual(["1"]);
    expect(forwarded.searchParams.getAll("similar_to_candidate")).toEqual(["2"]);
    expect(forwarded.searchParams.getAll("not_similar_to_candidate")).toEqual(["9"]);
    const body = await response.json();
    expect(body.similar_anchor).toEqual(blendAnchor);
  });

  it("rejects invalid multi-seed and contrastive combinations with HTTP 400", async () => {
    for (const query of [
      "not_similar_to_read=5",
      "similar_to_read=1&similar_to_read=2&similar_to_candidate=3&similar_to_candidate=4",
      "similar_to_read=1&not_similar_to_read=2&not_similar_to_candidate=3&not_similar_to_candidate=4",
      "similar_to_read=1&not_similar_to_read=1",
      "similar_to_candidate=2&not_similar_to_candidate=2",
      "similar_to_read=1&similar_to_candidate=2&search=ocean&search_mode=semantic",
      "similar_to_read=1&not_similar_to_candidate=2&sort=contrast",
    ]) {
      mockedEngineWithHeaders.mockReset();
      const response = await GET(
        makeEvent(
          `http://bookward.test/api/recommendations?status=recommended&${query}`,
        ),
      );
      expect(response.status).toBe(400);
      expect(mockedEngineWithHeaders).not.toHaveBeenCalled();
    }
  });

  it("rejects non-positive similarity IDs with HTTP 400", async () => {
    mockedEngineWithHeaders.mockReset();
    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&similar_to_read=0",
      ),
    );
    expect(response.status).toBe(400);
    expect(mockedEngineWithHeaders).not.toHaveBeenCalled();
  });

  it("forwards similar_to_read to engine and returns parsed similar_anchor metadata", async () => {
    mockedEngineWithHeaders.mockReset();
    const anchor = {
      entity_type: "read",
      entity_id: 42,
      title: "Piranesi",
      author: "Susanna Clarke",
      cache_status: "cached",
    };
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [
        {
          id: 10,
          title: "The Starless Sea",
          author: "Erin Morgenstern",
          description: "A subterranean library.",
          cover_url: "",
          source_url: "",
          release_date: "2019-11-05",
          date_kind: "published",
          genres: ["Fantasy"],
          score: 88,
          explanation: ["Cached embedding match"],
          status: "recommended",
          source_name: "Test Source",
        },
      ],
      headers: new Headers({
        "X-Bookward-Has-More": "false",
        "X-Bookward-Similar-Anchor": JSON.stringify(anchor),
      }),
    });

    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&similar_to_read=42",
      ),
    );
    expect(response.status).toBe(200);
    expect(mockedEngineWithHeaders).toHaveBeenCalledTimes(1);
    const [path] = mockedEngineWithHeaders.mock.calls[0];
    expect(path).toContain("similar_to_read=42");
    expect(response.headers.get("X-Bookward-Similar-Anchor")).toBe(
      JSON.stringify(anchor),
    );
    const body = await response.json();
    expect(body.items).toHaveLength(1);
    expect(body.similar_anchor).toEqual(anchor);
  });

  it("forwards similar_to_list to engine and returns parsed list similar_anchor metadata", async () => {
    mockedEngineWithHeaders.mockReset();
    const anchor = {
      entity_type: "list",
      entity_id: 7,
      title: "Cozy Space Opera",
      author: "",
      cache_status: "cached",
      seed_count: 2,
      total_seed_count: 3,
    };
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [],
      headers: new Headers({
        "X-Bookward-Has-More": "false",
        "X-Bookward-Similar-Anchor": JSON.stringify(anchor),
      }),
    });

    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&similar_to_list=7",
      ),
    );
    expect(response.status).toBe(200);
    expect(mockedEngineWithHeaders).toHaveBeenCalledTimes(1);
    const [path] = mockedEngineWithHeaders.mock.calls[0];
    expect(path).toContain("similar_to_list=7");
    expect(response.headers.get("X-Bookward-Similar-Anchor")).toBe(
      JSON.stringify(anchor),
    );
    const body = await response.json();
    expect(body.similar_anchor).toEqual(anchor);
  });

  it("rejects similar_to_list combined with other similarity anchors or invalid IDs with HTTP 400", async () => {
    mockedEngineWithHeaders.mockReset();
    for (const query of [
      "status=recommended&similar_to_list=7&similar_to_read=1",
      "status=recommended&similar_to_list=7&similar_to_candidate=2",
      "status=recommended&similar_to_list=0",
    ]) {
      const response = await GET(
        makeEvent(`http://bookward.test/api/recommendations?${query}`),
      );
      expect(response.status).toBe(400);
    }
    expect(mockedEngineWithHeaders).not.toHaveBeenCalled();
  });

  it("forwards multiple exclude_genre values while trimming empties and deduplicating", async () => {
    mockedEngineWithHeaders.mockReset();
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [],
      headers: new Headers({ "X-Bookward-Has-More": "false" }),
    });

    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&genre=Fantasy&exclude_genre=Horror&exclude_genre=%20%20&exclude_genre=Romance&exclude_genre=horror",
      ),
    );
    expect(response.status).toBe(200);
    expect(mockedEngineWithHeaders).toHaveBeenCalledTimes(1);
    const [path] = mockedEngineWithHeaders.mock.calls[0];
    const forwarded = new URL(`http://engine.local${path}`);
    expect(forwarded.searchParams.get("genre")).toBe("Fantasy");
    expect(forwarded.searchParams.getAll("exclude_genre")).toEqual([
      "Horror",
      "Romance",
    ]);
  });

  it("rejects more than 20 exclude_genre values with HTTP 400", async () => {
    mockedEngineWithHeaders.mockReset();
    const params = new URLSearchParams({ status: "recommended" });
    for (let idx = 0; idx < 21; idx += 1) {
      params.append("exclude_genre", `Genre ${idx}`);
    }
    const response = await GET(
      makeEvent(`http://bookward.test/api/recommendations?${params.toString()}`),
    );
    expect(response.status).toBe(400);
    expect(mockedEngineWithHeaders).not.toHaveBeenCalled();
  });

  it("rejects exclude_genre values longer than 100 characters with HTTP 400", async () => {
    mockedEngineWithHeaders.mockReset();
    const response = await GET(
      makeEvent(
        `http://bookward.test/api/recommendations?status=recommended&exclude_genre=${"x".repeat(101)}`,
      ),
    );
    expect(response.status).toBe(400);
    expect(mockedEngineWithHeaders).not.toHaveBeenCalled();
  });

  it("forwards valid published_after and published_before bounds to engine", async () => {
    mockedEngineWithHeaders.mockReset();
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [],
      headers: new Headers({ "X-Bookward-Has-More": "false" }),
    });

    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&published_after=2020&published_before=2025",
      ),
    );
    expect(response.status).toBe(200);
    expect(mockedEngineWithHeaders).toHaveBeenCalledTimes(1);
    const [path] = mockedEngineWithHeaders.mock.calls[0];
    const forwarded = new URL(`http://engine.local${path}`);
    expect(forwarded.searchParams.get("published_after")).toBe("2020");
    expect(forwarded.searchParams.get("published_before")).toBe("2025");
  });

  it("rejects out-of-range or inverted publication year bounds with HTTP 400", async () => {
    mockedEngineWithHeaders.mockReset();
    for (const query of [
      "published_after=999",
      "published_before=2101",
      "published_after=abcd",
      "published_after=2025&published_before=2020",
    ]) {
      const response = await GET(
        makeEvent(`http://bookward.test/api/recommendations?status=recommended&${query}`),
      );
      expect(response.status).toBe(400);
      const body = await response.json();
      expect(typeof body.message).toBe("string");
      expect(body.message.length).toBeGreaterThan(0);
    }
    expect(mockedEngineWithHeaders).not.toHaveBeenCalled();
  });

  it("forwards valid length buckets to engine and maps page_count on returned items", async () => {
    mockedEngineWithHeaders.mockReset();
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [
        {
          id: 11,
          title: "Piranesi",
          author: "Susanna Clarke",
          description: "A house of infinite halls.",
          cover_url: "",
          source_url: "",
          release_date: "2020-09-15",
          date_kind: "published",
          genres: ["Fantasy"],
          page_count: 245,
          score: 94,
          explanation: ["High match"],
          status: "recommended",
          source_name: "Test Source",
        },
      ],
      headers: new Headers({ "X-Bookward-Has-More": "false" }),
    });

    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&length=SHORT",
      ),
    );
    expect(response.status).toBe(200);
    expect(mockedEngineWithHeaders).toHaveBeenCalledTimes(1);
    const [path] = mockedEngineWithHeaders.mock.calls[0];
    const forwarded = new URL(`http://engine.local${path}`);
    expect(forwarded.searchParams.get("length")).toBe("short");
    const body = await response.json();
    expect(body.items).toHaveLength(1);
    expect(body.items[0].page_count).toBe(245);
  });

  it("rejects invalid length values with HTTP 400", async () => {
    mockedEngineWithHeaders.mockReset();
    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&length=novella",
      ),
    );
    expect(response.status).toBe(400);
    expect(mockedEngineWithHeaders).not.toHaveBeenCalled();
  });

  it("forwards search_mode=semantic and returns parsed semantic_search header and payload", async () => {
    mockedEngineWithHeaders.mockReset();
    const semanticMeta = {
      requested_mode: "semantic",
      effective_mode: "semantic",
      status: "active",
      reason: null,
      backend: "ollama",
      model: "nomic-embed-text",
      cached: false,
    };
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [
        {
          id: 21,
          title: "The Left Hand of Darkness",
          author: "Ursula K. Le Guin",
          description: "Diplomatic envoy on a winter world.",
          cover_url: "",
          source_url: "",
          release_date: "1969-03-01",
          date_kind: "published",
          genres: ["Science Fiction"],
          score: 86,
          explanation: ["Semantic match (0.86)"],
          status: "recommended",
          source_name: "Test Source",
        },
      ],
      headers: new Headers({
        "X-Bookward-Has-More": "false",
        "X-Bookward-Semantic-Search": JSON.stringify(semanticMeta),
      }),
    });

    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&search=melancholy+space+opera&search_mode=semantic",
      ),
    );
    expect(response.status).toBe(200);
    expect(mockedEngineWithHeaders).toHaveBeenCalledTimes(1);
    const [path] = mockedEngineWithHeaders.mock.calls[0];
    const forwarded = new URL(`http://engine.local${path}`);
    expect(forwarded.searchParams.get("search")).toBe("melancholy space opera");
    expect(forwarded.searchParams.get("search_mode")).toBe("semantic");
    expect(response.headers.get("X-Bookward-Semantic-Search")).toBe(
      JSON.stringify(semanticMeta),
    );
    const body = await response.json();
    expect(body.items).toHaveLength(1);
    expect(body.semantic_search).toEqual(semanticMeta);

    const missingEmbeddingsMeta = {
      requested_mode: "semantic",
      effective_mode: "literal",
      status: "fallback",
      reason: "missing_embeddings",
      backend: "ollama",
      model: "nomic-embed-text",
      cached: false,
    };
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [],
      headers: new Headers({
        "X-Bookward-Has-More": "false",
        "X-Bookward-Semantic-Search": JSON.stringify(missingEmbeddingsMeta),
      }),
    });
    const fallbackResponse = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&search=cozy+space&search_mode=semantic",
      ),
    );
    expect(fallbackResponse.status).toBe(200);
    expect(fallbackResponse.headers.get("X-Bookward-Semantic-Search")).toBe(
      JSON.stringify(missingEmbeddingsMeta),
    );
    const fallbackBody = await fallbackResponse.json();
    expect(fallbackBody.semantic_search).toEqual(missingEmbeddingsMeta);

    const partialSemanticMeta = {
      ...semanticMeta,
      literal_candidates: 7,
    };
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [],
      headers: new Headers({
        "X-Bookward-Has-More": "false",
        "X-Bookward-Semantic-Search": JSON.stringify(partialSemanticMeta),
      }),
    });
    const partialResponse = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=saved&search=quiet+coastal+mystery&search_mode=semantic",
      ),
    );
    expect(partialResponse.status).toBe(200);
    expect(partialResponse.headers.get("X-Bookward-Semantic-Search")).toBe(
      JSON.stringify(partialSemanticMeta),
    );
    expect((await partialResponse.json()).semantic_search).toEqual(
      partialSemanticMeta,
    );
  });

  it("rejects search_mode=semantic combined with similar_to_read or invalid search_mode with HTTP 400", async () => {
    mockedEngineWithHeaders.mockReset();
    for (const query of [
      "status=recommended&search=space&search_mode=semantic&similar_to_read=42",
      "status=recommended&search=space&search_mode=semantic&similar_to_candidate=9",
      "status=recommended&search=space&search_mode=semantic&similar_to_list=7",
      "status=recommended&search=space&search_mode=fuzzy",
    ]) {
      const response = await GET(
        makeEvent(`http://bookward.test/api/recommendations?${query}`),
      );
      expect(response.status).toBe(400);
    }
    expect(mockedEngineWithHeaders).not.toHaveBeenCalled();
  });

  it("forwards valid sort=release_asc to engine and omits default sort=score", async () => {
    mockedEngineWithHeaders.mockReset();
    mockedEngineWithHeaders.mockResolvedValue({
      data: [],
      headers: new Headers({ "X-Bookward-Has-More": "false" }),
    });

    const ascResponse = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&release_status=upcoming&sort=RELEASE_ASC",
      ),
    );
    expect(ascResponse.status).toBe(200);
    const [ascPath] = mockedEngineWithHeaders.mock.calls[0];
    const ascForwarded = new URL(`http://engine.local${ascPath}`);
    expect(ascForwarded.searchParams.get("release_status")).toBe("upcoming");
    expect(ascForwarded.searchParams.get("sort")).toBe("release_asc");

    const defaultResponse = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&sort=score",
      ),
    );
    expect(defaultResponse.status).toBe(200);
    const [defaultPath] = mockedEngineWithHeaders.mock.calls[1];
    const defaultForwarded = new URL(`http://engine.local${defaultPath}`);
    expect(defaultForwarded.searchParams.has("sort")).toBe(false);
  });

  it("forwards combined search_mode=semantic, sort=release_asc, and pagination offset to the engine", async () => {
    mockedEngineWithHeaders.mockReset();
    const semanticMeta = {
      requested_mode: "semantic",
      effective_mode: "semantic",
      status: "active",
      reason: null,
      backend: "fastembed",
      model: "BAAI/bge-small-en-v1.5",
      cached: true,
    };
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [
        {
          id: 31,
          title: "Tea Among the Asteroids",
          author: "Nora Finch",
          description: "A warm starship bakery story.",
          cover_url: "",
          source_url: "",
          release_date: "2027-09-15",
          date_kind: "day",
          genres: ["Fantasy"],
          score: 50,
          explanation: [],
          status: "recommended",
          source_name: "Upcoming Feed",
        },
      ],
      headers: new Headers({
        "X-Bookward-Has-More": "false",
        "X-Bookward-Semantic-Search": JSON.stringify(semanticMeta),
      }),
    });

    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&search=cozy+space&search_mode=semantic&sort=release_asc&limit=1&offset=1",
      ),
    );
    expect(response.status).toBe(200);
    const [path] = mockedEngineWithHeaders.mock.calls[0];
    const forwarded = new URL(`http://engine.local${path}`);
    expect(forwarded.searchParams.get("search")).toBe("cozy space");
    expect(forwarded.searchParams.get("search_mode")).toBe("semantic");
    expect(forwarded.searchParams.get("sort")).toBe("release_asc");
    expect(forwarded.searchParams.get("limit")).toBe("1");
    expect(forwarded.searchParams.get("offset")).toBe("1");
    expect(response.headers.get("X-Bookward-Semantic-Search")).toBe(
      JSON.stringify(semanticMeta),
    );
    const body = await response.json();
    expect(body.has_more).toBe(false);
    expect(body.semantic_search).toEqual(semanticMeta);
  });

  it("rejects invalid sort values with HTTP 400 and a clear message", async () => {
    mockedEngineWithHeaders.mockReset();
    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&sort=release_desc",
      ),
    );
    expect(response.status).toBe(400);
    const body = await response.json();
    expect(body.message).toContain("release_asc");
    expect(body.message).toContain("neutral");
    expect(mockedEngineWithHeaders).not.toHaveBeenCalled();
  });

  it("forwards sort=neutral to the engine", async () => {
    mockedEngineWithHeaders.mockReset();
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [],
      headers: new Headers({ "X-Bookward-Has-More": "false" }),
    });

    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&search=gift&sort=NEUTRAL&limit=12&offset=0",
      ),
    );
    expect(response.status).toBe(200);
    expect(mockedEngineWithHeaders).toHaveBeenCalledTimes(1);
    const [path] = mockedEngineWithHeaders.mock.calls[0];
    const forwarded = new URL(`http://engine.local${path}`);
    expect(forwarded.searchParams.get("search")).toBe("gift");
    expect(forwarded.searchParams.get("sort")).toBe("neutral");
  });

  it("forwards owned_only, book_format, and sort=release_asc together cleanly", async () => {
    mockedEngineWithHeaders.mockReset();
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [],
      headers: new Headers({ "X-Bookward-Has-More": "false" }),
    });

    const response = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=saved&owned_only=1&book_format=PRINT&sort=release_asc",
      ),
    );
    expect(response.status).toBe(200);
    expect(mockedEngineWithHeaders).toHaveBeenCalledTimes(1);
    const [path] = mockedEngineWithHeaders.mock.calls[0];
    const forwarded = new URL(`http://engine.local${path}`);
    expect(forwarded.searchParams.get("owned_only")).toBe("true");
    expect(forwarded.searchParams.get("book_format")).toBe("print");
    expect(forwarded.searchParams.get("sort")).toBe("release_asc");
  });

  it("forwards sort=contrast to engine and rejects contrast combined with similarity anchors", async () => {
    mockedEngineWithHeaders.mockReset();
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [],
      headers: new Headers({ "X-Bookward-Has-More": "false" }),
    });

    const okResponse = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&sort=CONTRAST&length=short&limit=12&offset=0",
      ),
    );
    expect(okResponse.status).toBe(200);
    const [okPath] = mockedEngineWithHeaders.mock.calls[0];
    const okForwarded = new URL(`http://engine.local${okPath}`);
    expect(okForwarded.searchParams.get("sort")).toBe("contrast");
    expect(okForwarded.searchParams.get("length")).toBe("short");

    for (const anchor of [
      "similar_to_read=42",
      "similar_to_candidate=99",
      "similar_to_list=7",
    ]) {
      mockedEngineWithHeaders.mockReset();
      const badResponse = await GET(
        makeEvent(
          `http://bookward.test/api/recommendations?status=recommended&sort=contrast&${anchor}`,
        ),
      );
      expect(badResponse.status).toBe(400);
      const body = await badResponse.json();
      expect(body.message).toMatch(/contrast/i);
      expect(mockedEngineWithHeaders).not.toHaveBeenCalled();
    }
  });

  it("forwards single and repeated genre values while trimming empties and deduplicating case-insensitively", async () => {
    mockedEngineWithHeaders.mockReset();
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [],
      headers: new Headers({ "X-Bookward-Has-More": "false" }),
    });

    const singleResponse = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&genre=Fantasy",
      ),
    );
    expect(singleResponse.status).toBe(200);
    const [singlePath] = mockedEngineWithHeaders.mock.calls[0];
    const singleForwarded = new URL(`http://engine.local${singlePath}`);
    expect(singleForwarded.searchParams.getAll("genre")).toEqual(["Fantasy"]);

    mockedEngineWithHeaders.mockReset();
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [],
      headers: new Headers({ "X-Bookward-Has-More": "false" }),
    });

    const multiResponse = await GET(
      makeEvent(
        "http://bookward.test/api/recommendations?status=recommended&genre=Fantasy&genre=%20%20&genre=Mystery&genre=fantasy",
      ),
    );
    expect(multiResponse.status).toBe(200);
    const [multiPath] = mockedEngineWithHeaders.mock.calls[0];
    const multiForwarded = new URL(`http://engine.local${multiPath}`);
    expect(multiForwarded.searchParams.getAll("genre")).toEqual([
      "Fantasy",
      "Mystery",
    ]);
  });

  it("rejects more than 20 genre values or values longer than 100 characters with HTTP 400", async () => {
    mockedEngineWithHeaders.mockReset();
    const params = new URLSearchParams({ status: "recommended" });
    for (let idx = 0; idx < 21; idx += 1) {
      params.append("genre", `Genre ${idx}`);
    }
    const tooManyResponse = await GET(
      makeEvent(`http://bookward.test/api/recommendations?${params.toString()}`),
    );
    expect(tooManyResponse.status).toBe(400);
    expect(mockedEngineWithHeaders).not.toHaveBeenCalled();

    const tooLongResponse = await GET(
      makeEvent(
        `http://bookward.test/api/recommendations?status=recommended&genre=${"x".repeat(101)}`,
      ),
    );
    expect(tooLongResponse.status).toBe(400);
    expect(mockedEngineWithHeaders).not.toHaveBeenCalled();
  });
});
