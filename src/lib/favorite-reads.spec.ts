import { describe, expect, it, vi } from "vitest";

vi.mock("#lib/server/engine.js", () => ({
  engine: vi.fn(),
  engineWithHeaders: vi.fn(),
  engineStatus: vi.fn(() => 502),
}));

import {
  formatSimilarSeedsKey,
  hasAnySimilarSeeds,
  readUrlSimilarSeeds,
  resolveNormalizedSimilarSeeds,
  validateSimilarSeeds,
} from "#lib/similar-seeds.js";
import {
  buildRecommendationsSearchParams,
  buildViewUrl,
  createUrlNavigationController,
  readUrlViewState,
  type UrlViewState,
} from "#lib/page-state.js";
import { parseSimilarAnchor } from "#lib/server/recommendations.js";
import { computeReadingYearWrapUp } from "#lib/reading-year-wrap-up.js";
import { engine, engineWithHeaders } from "#lib/server/engine.js";
import { PUT as putReadingHistory } from "../routes/api/reading-history/[id]/+server";
import { POST as postBulkEdit } from "../routes/api/reading-history/bulk-edit/+server";
import { GET as getRecommendations } from "../routes/api/recommendations/+server";

const mockedEngine = vi.mocked(engine);
const mockedEngineWithHeaders = vi.mocked(engineWithHeaders);

describe("favorite reads: similar-seeds & page-state", () => {
  it("parses, validates, and keys similar_to_favorites=1 exclusively", () => {
    const url = new URL("http://bookward.test/?similar_to_favorites=1");
    const parsed = readUrlSimilarSeeds(url.searchParams);
    expect(parsed.similarToFavorites).toBe(true);
    expect(hasAnySimilarSeeds(parsed)).toBe(true);
    expect(formatSimilarSeedsKey(parsed)).toBe("favorites");

    const resolved = resolveNormalizedSimilarSeeds({ similarToFavorites: true });
    expect(resolved.similarToFavorites).toBe(true);
    expect(resolved.similarToList).toBeNull();
    expect(resolved.similarToReads).toEqual([]);

    const conflictWithList = validateSimilarSeeds({
      similarToFavorites: true,
      similarToList: 7,
    });
    expect(conflictWithList.ok).toBe(false);

    const conflictWithRead = validateSimilarSeeds({
      similarToFavorites: true,
      similarToReads: [4],
    });
    expect(conflictWithRead.ok).toBe(false);
  });

  it("round-trips similar_to_favorites in page-state URL helpers and anchor parsing", () => {
    const url = new URL("http://bookward.test/?similar_to_favorites=1");
    const state = readUrlViewState(url);
    expect(state.view).toBe("discover");
    expect(state.similarToFavorites).toBe(true);

    const rebuilt = buildViewUrl(new URL("http://bookward.test/"), {
      view: "discover",
      decisionFilter: "all",
      similarToFavorites: true,
    });
    expect(rebuilt.searchParams.get("similar_to_favorites")).toBe("1");

    const params = buildRecommendationsSearchParams({
      status: "recommended",
      limit: 24,
      offset: 0,
      similarToFavorites: true,
    });
    expect(params.get("similar_to_favorites")).toBe("1");
    expect(params.has("similar_to_list")).toBe(false);

    const parsedAnchor = parseSimilarAnchor(
      JSON.stringify({
        entity_type: "favorites",
        entity_id: 0,
        title: "Favorite books",
        author: "",
        cache_status: "cached",
        seed_count: 2,
        total_seed_count: 3,
      }),
    );
    expect(parsedAnchor).toEqual({
      entity_type: "favorites",
      entity_id: 0,
      title: "Favorite books",
      author: "",
      cache_status: "cached",
      seed_count: 2,
      total_seed_count: 3,
    });

    let currentState: UrlViewState = {
      view: "decisions",
      decisionFilter: "read",
      digestMode: false,
      discoverSourceId: null,
      similarToRead: 12,
      similarToCandidate: null,
      similarToList: null,
      similarToFavorites: false,
      similarToReads: [12],
      similarToCandidates: [],
      notSimilarToReads: [],
      notSimilarToCandidates: [],
      discoverSearch: "",
      savedSearch: "",
      discoverGenre: "",
      savedGenre: "",
      discoverSort: "contrast",
    };
    const pushedUrls: string[] = [];
    const nav = createUrlNavigationController({
      getState: () => currentState,
      setState: (patch) => {
        currentState = { ...currentState, ...patch };
      },
      getDigestReviewRequested: () => false,
      getCurrentLocationUrl: () =>
        new URL("http://bookward.test/?view=decisions&decision=read"),
      pushUrl: (nextUrl) => {
        pushedUrls.push(nextUrl.toString());
      },
      scrollToTop: () => {},
    });

    nav.selectDiscoverSimilar({ entityType: "favorites" });
    expect(currentState.view).toBe("discover");
    expect(currentState.similarToFavorites).toBe(true);
    expect(currentState.similarToRead).toBeNull();
    expect(currentState.similarToReads).toEqual([]);
    expect(pushedUrls.at(-1)).toContain("similar_to_favorites=1");
  });
});

describe("favorite reads: year-in-review wrap-up", () => {
  it("computes year-scoped favoriteBooks including unrated and sub-5-star reads while leaving highestRatedBooks unchanged", () => {
    const baseItems = [
      {
        id: 1,
        title: "Five Star Non-Favorite",
        author: "Author A",
        rating: 5,
        read_at: "2026-02-01",
        page_count: 320,
        genres: ["Fantasy"],
        is_favorite: false,
      },
      {
        id: 2,
        title: "Three Star Favorite",
        author: "Author B",
        rating: 3,
        read_at: "2026-04-10",
        page_count: 280,
        genres: ["Fiction"],
        is_favorite: true,
      },
      {
        id: 3,
        title: "Unrated Favorite",
        author: "Author C",
        rating: null,
        read_at: "2026-06-15",
        page_count: 410,
        genres: ["Science Fiction"],
        is_favorite: true,
      },
      {
        id: 4,
        title: "Last Year Favorite",
        author: "Author D",
        rating: 5,
        read_at: "2025-11-20",
        page_count: 350,
        genres: ["Mystery"],
        is_favorite: true,
      },
    ];

    const wrapUp2026 = computeReadingYearWrapUp(baseItems, "2026");
    expect(wrapUp2026.favoriteBooks.map((b) => b.id)).toEqual([2, 3]);
    expect(wrapUp2026.favoriteBooks[0]?.isFavorite).toBe(true);
    expect(wrapUp2026.highestRatedBooks.map((b) => b.id)).toEqual([1, 2]);

    const wrapUpNoFavs = computeReadingYearWrapUp(
      baseItems.map((item) => ({ ...item, is_favorite: false })),
      "2026",
    );
    expect(wrapUpNoFavs.favoriteBooks).toEqual([]);
    expect(wrapUpNoFavs.highestRatedBooks.map((b) => b.id)).toEqual([1, 2]);
  });
});

describe("favorite reads: SvelteKit API proxies", () => {
  it("validates and forwards is_favorite in PUT /api/reading-history/[id]", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      id: 7,
      title: "Piranesi",
      author: "Susanna Clarke",
      rating: null,
      is_favorite: true,
      job_id: null,
    });

    const okRes = await putReadingHistory({
      params: { id: "7" },
      request: new Request("http://bookward.test/api/reading-history/7", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ is_favorite: true }),
      }),
    } as unknown as Parameters<typeof putReadingHistory>[0]);

    expect(okRes.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/reading-history/7", {
      method: "PUT",
      body: JSON.stringify({ is_favorite: true }),
    });
    const okJson = await okRes.json();
    expect(okJson.item.is_favorite).toBe(true);
    expect(okJson.job_id).toBeNull();

    const badRes = await putReadingHistory({
      params: { id: "7" },
      request: new Request("http://bookward.test/api/reading-history/7", {
        method: "PUT",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ is_favorite: "yes" }),
      }),
    } as unknown as Parameters<typeof putReadingHistory>[0]);
    expect(badRes.status).toBe(400);
  });

  it("validates and forwards is_favorite and restore items in POST /api/reading-history/bulk-edit", async () => {
    mockedEngine.mockReset();
    mockedEngine.mockResolvedValueOnce({
      updated: 1,
      skipped: 0,
      capped_count: 0,
      exclusion_changed_count: 0,
      items: [
        {
          id: 10,
          tags: [],
          previous_tags: [],
          exclude_from_recommendations: false,
          previous_excluded: false,
          is_favorite: true,
          previous_favorite: false,
          source: "manual",
          changed: true,
          capped_tags: [],
        },
      ],
      job_id: null,
    });

    const okRes = await postBulkEdit({
      request: new Request("http://bookward.test/api/reading-history/bulk-edit", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ ids: [10], is_favorite: true }),
      }),
    } as unknown as Parameters<typeof postBulkEdit>[0]);
    expect(okRes.status).toBe(200);
    expect(mockedEngine).toHaveBeenCalledWith("/api/reading-history/bulk-edit", {
      method: "POST",
      body: JSON.stringify({
        ids: [10],
        add_tags: [],
        remove_tags: [],
        is_favorite: true,
      }),
    });

    const badRes = await postBulkEdit({
      request: new Request("http://bookward.test/api/reading-history/bulk-edit", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ ids: [10], is_favorite: 1 }),
      }),
    } as unknown as Parameters<typeof postBulkEdit>[0]);
    expect(badRes.status).toBe(400);
  });

  it("forwards similar_to_favorites=1 in GET /api/recommendations and rejects conflicting parameters with HTTP 400", async () => {
    mockedEngineWithHeaders.mockReset();
    mockedEngineWithHeaders.mockResolvedValueOnce({
      data: [],
      headers: new Headers({
        "X-Bookward-Has-More": "false",
        "X-Bookward-Similar-Anchor": JSON.stringify({
          entity_type: "favorites",
          entity_id: 0,
          title: "Favorite books",
          author: "",
          cache_status: "cached",
          seed_count: 2,
          total_seed_count: 2,
        }),
      }),
    });

    const makeRecEvent = (urlStr: string) =>
      ({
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
      }) as unknown as Parameters<typeof getRecommendations>[0];

    const okRes = await getRecommendations(
      makeRecEvent(
        "http://bookward.test/api/recommendations?status=recommended&limit=8&offset=0&similar_to_favorites=1",
      ),
    );
    expect(okRes.status).toBe(200);
    expect(mockedEngineWithHeaders.mock.calls[0]?.[0]).toContain(
      "similar_to_favorites=1",
    );
    const okJson = await okRes.json();
    expect(okJson.similar_anchor).toEqual({
      entity_type: "favorites",
      entity_id: 0,
      title: "Favorite books",
      author: "",
      cache_status: "cached",
      seed_count: 2,
      total_seed_count: 2,
    });

    const conflictQueries = [
      "status=recommended&similar_to_favorites=1&similar_to_list=5",
      "status=recommended&similar_to_favorites=1&similar_to_read=3",
      "status=recommended&similar_to_favorites=1&search=space&search_mode=semantic",
      "status=recommended&similar_to_favorites=1&sort=contrast",
    ];
    for (const query of conflictQueries) {
      const res = await getRecommendations(
        makeRecEvent(`http://bookward.test/api/recommendations?${query}`),
      );
      expect(res.status, query).toBe(400);
    }
  });
});
