import { randomUUID } from "node:crypto";
import { isHttpError, isRedirect } from "@sveltejs/kit";
import { afterEach, describe, expect, it, vi } from "vitest";
import { actions, load } from "./+page.server";

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const fixtureProfileToken = randomUUID();
const rejectedFixtureApiKey = randomUUID();
const deferredFixtureApiKey = randomUUID();
const acceptedFixtureApiKey = randomUUID();
const fixtureEmbeddingApiKey = randomUUID();
const ignoredFixtureApiKey = randomUUID();
const fixtureCreatedToken = randomUUID();

describe("page actions", () => {
  it("keeps the Settings view compatible with an engine before the token migration", async () => {
    const overview = {
      recommendations: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };
    const fetchMock = vi.fn().mockImplementation(
      () => new Response(JSON.stringify(overview), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const result = (await load({
      url: new URL("http://afterword.test/?view=settings"),
      locals: { user: null },
    } as never)) as { profile: { api_tokens: unknown[] } };
    expect(result.profile.api_tokens).toEqual([]);
  });

  it("maps overview preparation status and candidate counts with safe fallbacks", async () => {
    const overviewWithPreparation = {
      counts: {
        reads: 0,
        candidates: 18,
        sources: 5,
        accepted_candidates: 14,
        recommended_candidates: 0,
        decision_candidates: 3,
      },
      preparation: {
        active: true,
        scanning: false,
        scoring: true,
      },
      recommendations: [],
      decisions: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };
    const fetchMock = vi.fn().mockImplementation(
      () =>
        new Response(JSON.stringify(overviewWithPreparation), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const explicit = (await load({
      url: new URL("http://afterword.test/"),
      locals: { user: null },
    } as never)) as {
      readCount: number;
      candidateCount: number;
      acceptedCandidateCount: number;
      priorDecisionCount: number;
      preparation: { active: boolean; scanning: boolean; scoring: boolean };
    };
    expect(explicit.readCount).toBe(0);
    expect(explicit.candidateCount).toBe(18);
    expect(explicit.acceptedCandidateCount).toBe(14);
    expect(explicit.priorDecisionCount).toBe(3);
    expect(explicit.preparation).toEqual({
      active: true,
      scanning: false,
      scoring: true,
    });

    const minimalOverview = {
      recommendations: [
        {
          id: 1,
          title: "Saved Book",
          author: "Author",
          description: "",
          cover_url: "",
          source_url: "https://example.com/1",
          release_date: null,
          date_kind: "unknown",
          genres: [],
          score: 80,
          metadata_confidence: 0.9,
          explanation: [],
          status: "saved",
          source_name: "Feed",
        },
      ],
      decisions: [
        {
          id: 2,
          title: "Passed Book",
          author: "Author",
          description: "",
          cover_url: "",
          source_url: "https://example.com/2",
          release_date: null,
          date_kind: "unknown",
          genres: [],
          score: 70,
          metadata_confidence: 0.9,
          explanation: [],
          status: "rejected",
          source_name: "Feed",
        },
      ],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };
    fetchMock.mockImplementation(
      () =>
        new Response(JSON.stringify(minimalOverview), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
    );

    const fallback = (await load({
      url: new URL("http://afterword.test/"),
      locals: { user: null },
    } as never)) as {
      candidateCount: number;
      acceptedCandidateCount: number;
      priorDecisionCount: number;
      preparation: { active: boolean; scanning: boolean; scoring: boolean };
    };
    expect(fallback.candidateCount).toBe(2);
    expect(fallback.acceptedCandidateCount).toBe(2);
    expect(fallback.priorDecisionCount).toBe(2);
    expect(fallback.preparation).toEqual({
      active: false,
      scanning: false,
      scoring: false,
    });
  });

  it("loads recommendations without creating or forwarding a device cookie", async () => {
    const pageBookKeys = [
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
      "isbn10",
      "isbn13",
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
    const overview = {
          recommendation_run_id: "run-1234",
          recommendations: [
            {
              id: 5,
              title: "Recommended book",
              author: "First Writer",
              description: "Recommended summary",
              cover_url: "https://covers.example/recommended.jpg",
              source_url: "https://books.example/recommended",
              source_id: 1,
              release_date: "2026-11-15",
              date_kind: "day",
              genres: ["Science Fiction"],
              score: 94,
              metadata_confidence: 0.92,
              explanation: ["Matches rated books", "Trusted list"],
              status: "recommended",
              normalized_key: "recommended-book::first-writer",
              created_at: "2026-10-01 00:00:00",
              updated_at: "2026-10-02 00:00:00",
              isbn13: "9780000000005",
              isbn10: "0000000005",
              score_batch_id: "batch-5",
              source_name: "A source",
              quality_work_id: "/works/OL5W",
              quality_provider: "openlibrary",
              quality_isbn13: "9780000000005",
              quality_isbn10: "0000000005",
            },
          ],
          decisions: [
            {
              id: 9,
              title: "Deferred book",
              author: "A Writer",
              description: "A description",
              cover_url: "https://covers.example/deferred.jpg",
              source_url: "https://books.example/deferred",
              source_id: 2,
              release_date: null,
              date_kind: "unknown",
              genres: ["Fantasy"],
              score: 81,
              metadata_confidence: 0.8,
              explanation: ["A good match"],
              status: "maybe_later",
              normalized_key: "deferred-book::a-writer",
              created_at: "2026-09-01 00:00:00",
              updated_at: "2026-09-02 00:00:00",
              isbn13: "9780000000009",
              isbn10: "0000000009",
              score_batch_id: "batch-9",
              source_name: "A source",
              quality_work_id: "/works/OL9W",
              quality_provider: "openlibrary",
              quality_isbn13: "9780000000009",
              quality_isbn10: "0000000009",
            },
          ],
          history: [],
          sources: [],
          settings: {
            embedding_backend: "local",
            embedding_model: "hashing-768",
            embedding_url: "",
            embedding_api_key_set: false,
            librarr_url: "",
            librarr_api_key_set: false,
            librarr_media_type: "audiobook",
            digest: {},
          },
    };
    const fetchMock = vi.fn().mockImplementation(
      () => new Response(JSON.stringify(overview), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const result = (await load({
      url: new URL("http://afterword.test/"),
      locals: { user: null },
    } as never)) as {
      recommendation_run_id: string;
      books: Array<Record<string, unknown>>;
      decisions: Array<Record<string, unknown>>;
    };
    expect(result.recommendation_run_id).toBe("run-1234");
    expect(Object.keys(result.books[0]).sort()).toEqual(pageBookKeys);
    expect(result.books).toEqual([
      {
        id: 5,
        recommendation_run_id: "run-1234",
        title: "Recommended book",
        author: "First Writer",
        cover_url: "https://covers.example/recommended.jpg",
        source_url: "https://books.example/recommended",
        source_id: 1,
        source_name: "A source",
        source_enabled: true,
        quality_status: null,
        published_on: "2026-11-15",
        published_kind: "day",
        first_publication_year: null,
        page_count: null,
        genres: ["Science Fiction"],
        genre_groups: [],
        series_label: null,
        series_name: null,
        series_volume: null,
        is_standalone: true,
        series_continuation: false,
        series_context: null,
        known_author: false,
        score: 94,
        metadata_confidence: 0.92,
        synopsis: "Recommended summary",
        opening_sentence: null,
        preview_url: null,
        explanation: ["Matches rated books", "Trusted list"],
        reason: "Matches rated books · Trusted list",
        status: "recommended",
        isbn13: "9780000000005",
        isbn10: "0000000005",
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
    ]);
    expect(Object.keys(result.decisions[0]).sort()).toEqual(pageBookKeys);
    expect(result.decisions).toEqual([
      {
        id: 9,
        recommendation_run_id: "",
        title: "Deferred book",
        author: "A Writer",
        cover_url: "https://covers.example/deferred.jpg",
        source_url: "https://books.example/deferred",
        source_id: 2,
        source_name: "A source",
        source_enabled: true,
        quality_status: null,
        published_on: null,
        published_kind: "unknown",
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
        score: 81,
        metadata_confidence: 0.8,
        synopsis: "A description",
        opening_sentence: null,
        preview_url: null,
        explanation: ["A good match"],
        reason: "A good match",
        status: "maybe_later",
        isbn13: "9780000000009",
        isbn10: "0000000009",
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
    ]);
    expect(fetchMock.mock.calls[0][0]).toContain("/api/overview?recommendation_limit=24");
    expect(fetchMock.mock.calls[0][1]?.headers).not.toHaveProperty("x-bookward-session");
  });

  it("throws a 503 string error without deprecation warnings when the engine is unavailable", async () => {
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => {});
    const fetchMock = vi
      .fn()
      .mockRejectedValue(new Error("connect ECONNREFUSED 127.0.0.1:8000"));
    vi.stubGlobal("fetch", fetchMock);

    let thrown: unknown;
    try {
      await load({
        url: new URL("http://afterword.test/"),
        locals: { user: null },
      } as never);
    } catch (error) {
      thrown = error;
    }

    expect(isHttpError(thrown, 503)).toBe(true);
    if (isHttpError(thrown, 503)) {
      expect(thrown.body.message).toBe(
        "Bookward's recommendation engine is unavailable.",
      );
    }
    expect(warnSpy).not.toHaveBeenCalled();
  });

  it("clears the session cookie and redirects to /login instead of throwing 503 when overview returns 401", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: "Authentication required" }), {
        status: 401,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const deleteCookie = vi.fn();

    let thrown: unknown;
    try {
      await load({
        url: new URL("http://afterword.test/?view=history"),
        request: new Request("http://afterword.test/?view=history"),
        cookies: { delete: deleteCookie },
        locals: { user: { id: "deleted-user", profile_id: "deleted-profile" } },
      } as never);
    } catch (error) {
      thrown = error;
    }

    expect(isRedirect(thrown)).toBe(true);
    if (isRedirect(thrown)) {
      expect(thrown.status).toBe(303);
      expect(thrown.location).toBe("/login?next=%2F%3Fview%3Dhistory");
    }
    expect(deleteCookie).toHaveBeenCalledWith(
      "bookward_session",
      expect.objectContaining({ path: "/", httpOnly: true, sameSite: "lax" }),
    );
  });

  it("marks a recommended book as read with whole, quarter-star, or cleared blank rating and no device session", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ status: "read", rating: 5 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ status: "read", rating: 4.25, read_id: 77, title: "Piranesi", author: "Susanna Clarke" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ status: "read", rating: null, read_id: 78, title: "Station Eleven", author: "Emily St. John Mandel" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("id", "42");
    body.set("rating", "5");
    const result = await actions.markRead!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message: "Marked Read and added to your history with a 5-star rating.",
      delta: {
        books: [{ id: 42, status: "read" }],
      },
    });
    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      expect.stringContaining("/api/recommendations/42/read"),
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ rating: 5 }),
      }),
    );

    const quarterBody = new FormData();
    quarterBody.set("id", "43");
    quarterBody.set("rating", "4.25");
    const quarterResult = await actions.markRead!({
      request: new Request("http://afterword.test", { method: "POST", body: quarterBody }),
    } as never);
    expect(quarterResult).toMatchObject({
      message: "Marked Read and added to your history with a 4.25-star rating.",
      delta: {
        books: [{ id: 43, status: "read" }],
        read: expect.objectContaining({ id: 77, rating: 4.25 }),
      },
    });
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      expect.stringContaining("/api/recommendations/43/read"),
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ rating: 4.25 }),
      }),
    );

    // Cleared rating submits rating="" -> omitted rating -> unrated read
    const clearedBody = new FormData();
    clearedBody.set("id", "44");
    clearedBody.set("rating", "");
    const clearedResult = await actions.markRead!({
      request: new Request("http://afterword.test", { method: "POST", body: clearedBody }),
    } as never);
    expect(clearedResult).toEqual({
      message: "Marked Read and added to your history.",
      delta: {
        books: [{ id: 44, status: "read" }],
        read: {
          id: 78,
          candidate_id: 44,
          title: "Station Eleven",
          author: "Emily St. John Mandel",
          rating: null,
          read_at: null,
          already_present: false,
        },
      },
    });
    expect(fetchMock).toHaveBeenNthCalledWith(
      3,
      expect.stringContaining("/api/recommendations/44/read"),
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({}),
      }),
    );
  });

  it("rejects out-of-range and unsupported non-quarter manual read ratings without contacting the engine", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    for (const invalid of ["6", "0", "-0.25", "5.25", "3.33", "4.3", "0.1", "NaN"]) {
      const body = new FormData();
      body.set("id", "42");
      body.set("rating", invalid);
      const result = (await actions.markRead!({
        request: new Request("http://afterword.test", { method: "POST", body }),
        cookies: { get: vi.fn() },
      } as never)) as { status: number; data: { message: string } };

      expect(result.status).toBe(400);
      expect(result.data.message).toContain("0.25-star increments");
    }

    const fileBody = new FormData();
    fileBody.set("id", "42");
    fileBody.set("rating", new File(["4"], "rating.txt", { type: "text/plain" }));
    const fileResult = await actions.markRead!({
      request: new Request("http://afterword.test", { method: "POST", body: fileBody }),
      cookies: { get: vi.fn() },
    } as never);
    expect(fileResult).toMatchObject({ status: 400 });
    expect(fetchMock).not.toHaveBeenCalled();

    const invalidDateBody = new FormData();
    invalidDateBody.set("id", "42");
    invalidDateBody.set("read_at", "10/2024");
    const invalidDateResult = await actions.markRead!({
      request: new Request("http://afterword.test", { method: "POST", body: invalidDateBody }),
      cookies: { get: vi.fn() },
    } as never);
    expect(invalidDateResult).toMatchObject({
      status: 400,
      data: {
        error: true,
        message: "Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).",
        fieldErrors: {
          read_at: "Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).",
        },
      },
    });

    const futureDateBody = new FormData();
    futureDateBody.set("id", "42");
    futureDateBody.set("read_at", "2099-01-01");
    futureDateBody.set("timezone", "UTC");
    const futureDateResult = await actions.markRead!({
      request: new Request("http://afterword.test", { method: "POST", body: futureDateBody }),
      cookies: { get: vi.fn() },
    } as never);
    expect(futureDateResult).toMatchObject({
      status: 400,
      data: {
        error: true,
        message: "Completion date cannot be in the future.",
        fieldErrors: {
          read_at: "Completion date cannot be in the future.",
        },
      },
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("creates and revokes API tokens through the engine actions", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ token: fixtureProfileToken }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ revoked: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const createBody = new FormData();
    createBody.set("name", "Home Assistant");
    await expect(
      actions.createApiToken!({
        request: new Request("http://afterword.test", {
          method: "POST",
          body: createBody,
        }),
      } as never),
    ).resolves.toEqual({
      message: "API token created. Copy it now; it will not be shown again.",
      token: fixtureProfileToken,
    });

    const revokeBody = new FormData();
    revokeBody.set("id", "4");
    await expect(
      actions.revokeApiToken!({
        request: new Request("http://afterword.test", {
          method: "POST",
          body: revokeBody,
        }),
      } as never),
    ).resolves.toEqual({
      message: "API token revoked.",
      delta: {
        apiTokenRevokedId: 4,
      },
    });
    expect(fetchMock.mock.calls[0][0]).toBe(
      "http://127.0.0.1:8000/api/settings/api-tokens",
    );
    expect(fetchMock.mock.calls[1][0]).toBe(
      "http://127.0.0.1:8000/api/settings/api-tokens/4",
    );
  });

  it("sends the reader's timezone with a timed snooze", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: 9, status: "maybe_later" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("id", "9");
    body.set("status", "maybe_later");
    body.set("defer_until", "2027-03-01");
    body.set("timezone", "America/Phoenix");
    await actions.decide!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      action: "maybe_later",
      defer_until: "2027-03-01",
      timezone: "America/Phoenix",
    });
  });

  it("saves the snooze length and rejects lengths that are not offered", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ snooze_months: 6 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const submit = (months: string) => {
      const body = new FormData();
      body.set("months", months);
      return actions.setSnoozeLength!({
        request: new Request("http://afterword.test", { method: "POST", body }),
      } as never);
    };
    expect(await submit("5")).toMatchObject({ status: 400 });
    expect(fetchMock).not.toHaveBeenCalled();
    expect(await submit("6")).toMatchObject({
      message: "Snooze now lasts 6 months.",
      delta: { profile: { snooze_months: 6 } },
    });
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({ months: 6 });
  });

  it("does not report success when no series hold was released", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ removed: false, released: null }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      ),
    );
    const body = new FormData();
    body.set("key", "mistborn");
    body.set("name", "Mistborn");
    const result = await actions.releaseSeriesHold!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toMatchObject({
      status: 404,
      data: { message: expect.stringContaining("nothing was released") },
    });
  });

  it("maps shortlist decisions to the engine feedback contract", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        new Response(JSON.stringify({ id: 7, status: "saved" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("id", "7");
    body.set("status", "saved");
    const result = await actions.decide!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toEqual({
      message: "Saved to your shortlist.",
      delta: {
        books: [{ id: 7, status: "saved" }],
      },
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/recommendations/7/feedback",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ action: "save" }),
      }),
    );
  });

  it("forwards the recommendation run with explicit feedback", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: 7, status: "saved" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("id", "7");
    body.set("status", "saved");
    body.set("run_id", "run-1234");
    await actions.decide!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      action: "save",
      run_id: "run-1234",
    });
  });

  it("sends Snooze with its return date and exposes its undo token", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: 9, status: "maybe_later", decision_id: 55, defer_until: "2027-03-01" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("id", "9");
    body.set("status", "maybe_later");
    const undated = (await actions.decide!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never)) as { status: number };
    expect(undated.status).toBe(400);
    expect(fetchMock).not.toHaveBeenCalled();
    body.set("defer_until", "2027-03-01");
    const result = await actions.decide!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message: "Snoozed until Mar 1, 2027.",
      undo_id: 55,
      id: 9,
      undo_label: "snoozing this book",
      delta: {
        books: [{ id: 9, status: "maybe_later", defer_until: "2027-03-01" }],
      },
    });
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      action: "maybe_later",
      defer_until: "2027-03-01",
    });
  });

  it("forwards an Undo request with the server-issued decision ID", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: 9, status: "recommended" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("id", "9");
    body.set("decision_id", "55");
    const result = await actions.undoDecision!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message: "Decision undone.",
      delta: {
        books: [{ id: 9, status: "recommended" }],
      },
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/recommendations/9/undo",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ decision_id: 55 }),
      }),
    );
  });

  it("returns the server-restored status from single and bulk undoDecision without guessing", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 9, status: "imported" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            undone: 2,
            items: [
              { id: 7, status: "recommended" },
              { id: 8, status: "imported" },
            ],
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const undoBody = new FormData();
    undoBody.set("id", "9");
    undoBody.set("decision_id", "77");
    const undoResult = await actions.undoDecision!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: undoBody,
      }),
    } as never);
    expect(undoResult).toEqual({
      message: "Decision undone.",
      delta: {
        books: [{ id: 9, status: "imported" }],
      },
      undone_items: [{ id: 9, status: "imported" }],
    });

    const bulkUndoBody = new FormData();
    bulkUndoBody.append("id", "7");
    bulkUndoBody.append("decision_id", "21");
    bulkUndoBody.append("id", "8");
    bulkUndoBody.append("decision_id", "22");
    const bulkUndoResult = await actions.undoDecision!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: bulkUndoBody,
      }),
    } as never);
    expect(bulkUndoResult).toEqual({
      message: "Decisions undone.",
      delta: {
        books: [
          { id: 7, status: "recommended" },
          { id: 8, status: "imported" },
        ],
      },
      undone_items: [
        { id: 7, status: "recommended" },
        { id: 8, status: "imported" },
      ],
    });
  });

  it("forwards shortlist_position and compacted shortlistPositions from decide and undoDecision", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 9,
            status: "rejected",
            shortlist_position: null,
            positions: [{ id: 10, shortlist_position: 1 }],
            decision_id: 81,
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 9,
            status: "saved",
            shortlist_position: 1,
            positions: [
              { id: 9, shortlist_position: 1 },
              { id: 10, shortlist_position: 2 },
            ],
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const rejectBody = new FormData();
    rejectBody.set("id", "9");
    rejectBody.set("status", "rejected");
    const rejectResult = await actions.decide!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: rejectBody,
      }),
    } as never);
    expect(rejectResult).toMatchObject({
      delta: {
        books: [{ id: 9, status: "rejected", shortlist_position: null }],
        shortlistPositions: [{ id: 10, shortlist_position: 1 }],
      },
    });

    const undoBody = new FormData();
    undoBody.set("id", "9");
    undoBody.set("decision_id", "81");
    const undoResult = await actions.undoDecision!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: undoBody,
      }),
    } as never);
    expect(undoResult).toEqual({
      message: "Decision undone.",
      delta: {
        books: [{ id: 9, status: "saved", shortlist_position: 1 }],
        shortlistPositions: [
          { id: 9, shortlist_position: 1 },
          { id: 10, shortlist_position: 2 },
        ],
      },
      undone_items: [{ id: 9, status: "saved" }],
    });
  });

  it("exposes a restore Undo token when returning a book to Discover", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: 9, status: "recommended", decision_id: 61 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("id", "9");
    body.set("status", "recommended");
    const result = await actions.decide!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message: "Returned to Discover.",
      undo_id: 61,
      id: 9,
      undo_label: "restoring this book",
      delta: {
        books: [{ id: 9, status: "recommended" }],
      },
    });
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      action: "restore",
    });
  });

  it("includes undone_items when undoDecision restores a History or Shortlist status", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 126, status: "maybe_later" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            undone: 2,
            items: [
              { id: 126, status: "rejected" },
              { id: 127, status: "saved" },
            ],
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const singleBody = new FormData();
    singleBody.set("id", "126");
    singleBody.set("decision_id", "61");
    const singleResult = await actions.undoDecision!({
      request: new Request("http://afterword.test", { method: "POST", body: singleBody }),
    } as never);
    expect(singleResult).toEqual({
      message: "Decision undone.",
      delta: {
        books: [{ id: 126, status: "maybe_later" }],
      },
      undone_items: [{ id: 126, status: "maybe_later" }],
    });

    const bulkBody = new FormData();
    bulkBody.append("id", "126");
    bulkBody.append("decision_id", "62");
    bulkBody.append("id", "127");
    bulkBody.append("decision_id", "63");
    const bulkResult = await actions.undoDecision!({
      request: new Request("http://afterword.test", { method: "POST", body: bulkBody }),
    } as never);
    expect(bulkResult).toEqual({
      message: "Decisions undone.",
      delta: {
        books: [
          { id: 126, status: "rejected" },
          { id: 127, status: "saved" },
        ],
      },
      undone_items: [
        { id: 126, status: "rejected" },
        { id: 127, status: "saved" },
      ],
    });
  });

  it("routes multi-item Undo requests to bulk-undo and propagates 409 conflicts", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ undone: 2 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Only the latest decision can be undone" }), {
          status: 409,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const body = new FormData();
    body.append("id", "7");
    body.append("decision_id", "21");
    body.append("id", "8");
    body.append("decision_id", "22");
    const result = await actions.undoDecision!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message: "Decisions undone.",
      delta: {
        books: [
          { id: 7, status: "recommended" },
          { id: 8, status: "recommended" },
        ],
      },
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/recommendations/bulk-undo",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          decisions: [
            { id: 7, decision_id: 21 },
            { id: 8, decision_id: 22 },
          ],
        }),
      }),
    );

    const conflict = (await actions.undoDecision!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never)) as { status: number; data: { message: string; error: boolean } };
    expect(conflict.status).toBe(409);
    expect(conflict.data).toEqual({
      message: "Only the latest decision can be undone",
      error: true,
    });

    const invalid = new FormData();
    invalid.append("id", "7");
    invalid.append("id", "8");
    invalid.append("decision_id", "21");
    const badRequest = (await actions.undoDecision!({
      request: new Request("http://afterword.test", { method: "POST", body: invalid }),
    } as never)) as { status: number; data: { message: string } };
    expect(badRequest.status).toBe(400);
  });

  it("rejects an invalid URL when adding a custom source without contacting the engine", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    for (const invalidUrl of [
      "not-a-url",
      "",
      null,
      new File(["https://books.example/list"], "url.txt"),
    ]) {
      const body = new FormData();
      body.set("label", "Invalid source");
      if (invalidUrl !== null) body.set("url", invalidUrl);

      const result = await actions.source!({
        request: new Request("http://afterword.test", { method: "POST", body }),
      } as never);

      expect(result).toMatchObject({
        status: 400,
        data: { message: "Add a valid name and public URL.", error: true },
      });
    }

    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not save a custom source when preview finds no books", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        new Response(JSON.stringify({ count: 0 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("label", "Empty list");
    body.set("url", "https://books.example/list");
    const result = (await actions.source!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never)) as { status: number; data: { message: string } };
    expect(result.status).toBe(400);
    expect(result.data.message).toContain("No recognizable books");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("rejects a custom source when tagged feed entries do not match genre filters", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          count: 0,
          raw_count: 4,
          untagged_count: 0,
        }),
        {
          status: 200,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("label", "Tagged Romance Feed");
    body.set("url", "https://books.example/romance.xml");
    body.set("includeGenres", "science fiction");
    const result = (await actions.source!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never)) as { status: number; data: { message: string; error: boolean } };
    expect(result).toMatchObject({
      status: 400,
      data: {
        message: "0 of 4 books in this feed matched these filters. Confirm to save anyway.",
        sourceZeroMatchConfirm: { rawCount: 4 },
      },
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("persists the resolved feed URL from preview while keeping the website hostname as default name", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            count: 3,
            url: "https://feeds.newsletter.example/books.atom",
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 12, job_id: 4 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("url", "https://www.newsletter.example");
    const result = await actions.source!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toEqual({
      message:
        "Permanent source added; its first scan is queued (3 books detected).",
      delta: {
        sourceUpsert: {
          id: 12,
          name: "newsletter.example",
          label: "newsletter.example",
          url: "https://feeds.newsletter.example/books.atom",
          enabled: 1,
          kind: "web",
          is_default: 0,
          is_custom: true,
          lifecycle: "permanent",
          filters: { include_genres: [], exclude_genres: [] },
          last_status: null,
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
      job_id: "4",
      source_id: 12,
    });
    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      "http://127.0.0.1:8000/api/sources/preview",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          url: "https://www.newsletter.example",
          filters: { include_genres: [], exclude_genres: [] },
        }),
      }),
    );
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      "http://127.0.0.1:8000/api/sources",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          name: "newsletter.example",
          url: "https://feeds.newsletter.example/books.atom",
          lifecycle: "permanent",
          filters: { include_genres: [], exclude_genres: [] },
        }),
      }),
    );
  });

  it("looks up the existing feed without requesting a recommendation overview", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json([{ id: 7, kind: "web", url: "https://books.example/list" }]))
      .mockResolvedValueOnce(Response.json({ count: 3 }));
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("id", "7");
    body.set("intent", "preview");
    const result = await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toMatchObject({ message: expect.stringContaining("Preview matched 3") });
    expect(fetchMock.mock.calls.map(([url]) => new URL(url).pathname)).toEqual([
      "/api/sources",
      "/api/sources/preview",
    ]);
  });

  it("saves normalized source genre filters after previewing matches", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ count: 3, raw_count: 10 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ saved: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("id", "7");
    body.set("url", "https://books.example/list");
    body.set("currentUrl", "https://books.example/list");
    body.set("includeGenres", " Science fiction, fantasy, science fiction ");
    body.set("excludeGenres", " romance ");
    const result = await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toEqual({
      message: "Source filters updated (3 books matched); a fresh scan is queued.",
      delta: {
        sourcePatch: {
          id: 7,
          filters: {
            include_genres: ["Science fiction", "fantasy"],
            exclude_genres: ["romance"],
          },
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });
    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      "http://127.0.0.1:8000/api/sources/preview",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          url: "https://books.example/list",
          filters: {
            include_genres: ["Science fiction", "fantasy"],
            exclude_genres: ["romance"],
          },
        }),
      }),
    );
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      "http://127.0.0.1:8000/api/sources/7",
      expect.objectContaining({
        method: "PUT",
        body: JSON.stringify({
          filters: {
            include_genres: ["Science fiction", "fantasy"],
            exclude_genres: ["romance"],
          },
        }),
      }),
    );
  });

  it("warns and requires confirmation before saving zero-match source filters", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ count: 0, raw_count: 12 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ count: 0, raw_count: 12 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ saved: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const unconfirmed = new FormData();
    unconfirmed.set("id", "7");
    unconfirmed.set("url", "https://books.example/list");
    unconfirmed.set("currentUrl", "https://books.example/list");
    unconfirmed.set("includeGenres", "cyberpunk");
    const warning = (await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: unconfirmed,
      }),
    } as never)) as {
      status: number;
      data: {
        message: string;
        zeroMatchConfirm?: { id: number; rawCount: number };
      };
    };
    expect(warning.status).toBe(400);
    expect(warning.data.message).toContain("0 of 12 books");
    expect(warning.data.zeroMatchConfirm).toMatchObject({ id: 7, rawCount: 12 });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    const confirmed = new FormData();
    confirmed.set("id", "7");
    confirmed.set("url", "https://books.example/list");
    confirmed.set("currentUrl", "https://books.example/list");
    confirmed.set("includeGenres", "cyberpunk");
    confirmed.set("confirmZeroMatch", "1");
    const saved = await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: confirmed,
      }),
    } as never);
    expect(saved).toEqual({
      message:
        "Zero-match source filters confirmed and saved; a fresh scan is queued.",
      delta: {
        sourcePatch: {
          id: 7,
          filters: {
            include_genres: ["cyberpunk"],
            exclude_genres: [],
          },
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("saves filter edits on an unchanged URL even when live preview fails", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Upstream feed timed out." }), {
          status: 400,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 7, job_id: "job-recover-7" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      // When url is omitted from the form, look up existing.url and still treat urlChanged as false
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify([
            {
              id: 8,
              name: "Failing Feed",
              url: "https://books.example/failing",
              kind: "web",
              enabled: 1,
              is_default: 0,
              is_custom: true,
              lifecycle: "permanent",
              filters: { include_genres: ["horror"], exclude_genres: [] },
            },
          ]),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Upstream HTTP 502" }), {
          status: 400,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 8, job_id: "job-recover-8" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const body = new FormData();
    body.set("id", "7");
    body.set("url", "https://books.example/failing");
    body.set("currentUrl", "https://books.example/failing");
    body.set("includeGenres", "Science fiction");
    body.set("excludeGenres", "Romance");
    body.set("intent", "save");
    const result = await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message:
        "Source filters updated (live preview unavailable); a fresh scan is queued.",
      job_id: "job-recover-7",
      delta: {
        sourcePatch: {
          id: 7,
          filters: {
            include_genres: ["Science fiction"],
            exclude_genres: ["Romance"],
          },
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });
    expect(fetchMock.mock.calls.slice(0, 2).map(([url]) => new URL(url).pathname)).toEqual([
      "/api/sources/preview",
      "/api/sources/7",
    ]);

    const omittedUrlBody = new FormData();
    omittedUrlBody.set("id", "8");
    omittedUrlBody.set("includeGenres", "Fantasy");
    omittedUrlBody.set("intent", "save");
    const omittedUrlResult = await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: omittedUrlBody,
      }),
    } as never);

    expect(omittedUrlResult).toEqual({
      message:
        "Source filters updated (live preview unavailable); a fresh scan is queued.",
      job_id: "job-recover-8",
      delta: {
        sourcePatch: {
          id: 8,
          filters: {
            include_genres: ["Fantasy"],
            exclude_genres: [],
          },
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });
    expect(fetchMock.mock.calls.slice(2).map(([url]) => new URL(url).pathname)).toEqual([
      "/api/sources",
      "/api/sources/preview",
      "/api/sources/8",
    ]);
  });

  it("clears all source filters on an unchanged URL without calling preview", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({ id: 7, job_id: "job-clear-7" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const body = new FormData();
    body.set("id", "7");
    body.set("url", "https://books.example/failing");
    body.set("currentUrl", "https://books.example/failing");
    body.set("includeGenres", "");
    body.set("excludeGenres", "");
    body.set("intent", "save");
    const result = await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message: "Source filters updated; a fresh scan is queued.",
      job_id: "job-clear-7",
      delta: {
        sourcePatch: {
          id: 7,
          filters: {
            include_genres: [],
            exclude_genres: [],
          },
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenNthCalledWith(
      1,
      "http://127.0.0.1:8000/api/sources/7",
      expect.objectContaining({
        method: "PUT",
        body: JSON.stringify({
          filters: {
            include_genres: [],
            exclude_genres: [],
          },
        }),
      }),
    );
  });

  it("saves active filters on an empty feed (raw_count 0) without zeroMatchConfirm when URL is unchanged", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ count: 0, raw_count: 0 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 7, job_id: "job-empty-7" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const body = new FormData();
    body.set("id", "7");
    body.set("url", "https://books.example/empty");
    body.set("currentUrl", "https://books.example/empty");
    body.set("includeGenres", "mystery");
    body.set("intent", "save");
    const result = await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message: "Source filters updated (0 books matched); a fresh scan is queued.",
      job_id: "job-empty-7",
      delta: {
        sourcePatch: {
          id: 7,
          filters: {
            include_genres: ["mystery"],
            exclude_genres: [],
          },
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });
    expect(fetchMock.mock.calls.map(([url]) => new URL(url).pathname)).toEqual([
      "/api/sources/preview",
      "/api/sources/7",
    ]);
  });

  it("still fails on preview errors for explicit preview or changed URLs, and on PUT errors", async () => {
    const fetchMock = vi
      .fn()
      // 1: explicit intent="preview" error
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Preview fetch failed (HTTP 502)." }), {
          status: 400,
          headers: { "content-type": "application/json" },
        }),
      )
      // 2: urlChanged=true save preview error
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Could not reach new URL." }), {
          status: 400,
          headers: { "content-type": "application/json" },
        }),
      )
      // 3-4: unchanged URL preview fails, then PUT fails with 503
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Upstream timeout." }), {
          status: 400,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Engine unavailable." }), {
          status: 503,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const previewBody = new FormData();
    previewBody.set("id", "7");
    previewBody.set("url", "https://books.example/failing");
    previewBody.set("currentUrl", "https://books.example/failing");
    previewBody.set("includeGenres", "fantasy");
    previewBody.set("intent", "preview");
    const previewFailure = (await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: previewBody,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(previewFailure.status).toBe(400);
    expect(previewFailure.data.message).toBe("Preview fetch failed (HTTP 502).");

    const urlChangeBody = new FormData();
    urlChangeBody.set("id", "7");
    urlChangeBody.set("url", "https://books.example/new-failing");
    urlChangeBody.set("currentUrl", "https://books.example/old");
    urlChangeBody.set("includeGenres", "fantasy");
    urlChangeBody.set("intent", "save");
    const urlChangeFailure = (await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: urlChangeBody,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(urlChangeFailure.status).toBe(400);
    expect(urlChangeFailure.data.message).toBe("Could not reach new URL.");

    const putErrorBody = new FormData();
    putErrorBody.set("id", "7");
    putErrorBody.set("url", "https://books.example/failing");
    putErrorBody.set("currentUrl", "https://books.example/failing");
    putErrorBody.set("includeGenres", "fantasy");
    putErrorBody.set("intent", "save");
    const putFailure = (await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: putErrorBody,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(putFailure.status).toBe(503);
    expect(putFailure.data.message).toBe(
      "Bookward's recommendation engine is unavailable.",
    );
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it("previews and updates custom source URLs and switches lifecycles both ways", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ count: 5, raw_count: 6 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ count: 5, raw_count: 6 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 7 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 7, lifecycle: "permanent" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const previewForm = new FormData();
    previewForm.set("id", "7");
    previewForm.set("url", "https://books.example/new-feed");
    previewForm.set("currentUrl", "https://books.example/old-feed");
    previewForm.set("intent", "preview");
    const previewResult = await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: previewForm,
      }),
    } as never);
    expect(previewResult).toMatchObject({
      message: "Preview matched 5 of 6 books.",
      sourcePreview: { id: 7, url: "https://books.example/new-feed", count: 5, rawCount: 6 },
    });

    const saveForm = new FormData();
    saveForm.set("id", "7");
    saveForm.set("url", "https://books.example/new-feed");
    saveForm.set("currentUrl", "https://books.example/old-feed");
    saveForm.set("intent", "save");
    const saveResult = await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: saveForm,
      }),
    } as never);
    expect(saveResult).toEqual({
      message: "Source updated (5 books matched); a fresh scan is queued.",
      delta: {
        sourcePatch: {
          id: 7,
          filters: { include_genres: [], exclude_genres: [] },
          url: "https://books.example/new-feed",
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });
    expect(fetchMock).toHaveBeenNthCalledWith(
      3,
      "http://127.0.0.1:8000/api/sources/7",
      expect.objectContaining({
        method: "PUT",
        body: JSON.stringify({
          filters: { include_genres: [], exclude_genres: [] },
          url: "https://books.example/new-feed",
        }),
      }),
    );

    const permanentForm = new FormData();
    permanentForm.set("id", "7");
    const permanentResult = await actions.switchSourceToPermanent!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: permanentForm,
      }),
    } as never);
    expect(permanentResult).toEqual({
      message: "Source changed to a permanent feed; a fresh scan is queued.",
      delta: {
        sourcePatch: { id: 7, lifecycle: "permanent" },
      },
    });

    fetchMock
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ count: 4, raw_count: 4 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 7, enabled: 0, job_id: null }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ id: 7, enabled: 0, lifecycle: "permanent", job_id: null }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      );

    const disabledSaveForm = new FormData();
    disabledSaveForm.set("id", "7");
    disabledSaveForm.set("url", "https://books.example/disabled-feed");
    disabledSaveForm.set("currentUrl", "https://books.example/new-feed");
    disabledSaveForm.set("intent", "save");
    const disabledSaveResult = await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: disabledSaveForm,
      }),
    } as never);
    expect(disabledSaveResult).toEqual({
      message: "Source updated (4 books matched).",
      delta: {
        sourcePatch: {
          id: 7,
          filters: { include_genres: [], exclude_genres: [] },
          url: "https://books.example/disabled-feed",
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });

    const disabledPermanentForm = new FormData();
    disabledPermanentForm.set("id", "7");
    const disabledPermanentResult = await actions.switchSourceToPermanent!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: disabledPermanentForm,
      }),
    } as never);
    expect(disabledPermanentResult).toEqual({
      message: "Source changed to a permanent feed.",
      delta: {
        sourcePatch: { id: 7, lifecycle: "permanent" },
      },
    });
  });

  it("allows untagged include_genres feeds across source, editSource, and configureSourceFilters while rejecting empty feeds", async () => {
    const fetchMock = vi
      .fn()
      // 1-2: actions.source accepts untagged include_genres feed
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            count: 0,
            raw_count: 25,
            untagged_count: 25,
            url: "https://feeds.example/untagged.xml",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 19 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      // 3: actions.source rejects empty feed (raw_count: 0, untagged_count: 0)
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            count: 0,
            raw_count: 0,
            untagged_count: 0,
            url: "https://feeds.example/empty.xml",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      // 4-6: actions.editSource accepts URL change for include_genres source when untagged_count > 0
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify([
            {
              id: 19,
              label: "Sci-Fi List",
              url: "https://feeds.example/old.xml",
              kind: "web",
              enabled: true,
              is_default: false,
              is_custom: true,
              filters: { include_genres: ["Science fiction"], exclude_genres: [] },
            },
          ]),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            count: 0,
            raw_count: 18,
            untagged_count: 18,
            url: "https://feeds.example/new-untagged.xml",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 19, job_id: "job-19" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      // 7: actions.configureSourceFilters preview reports both matched and untagged counts
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            count: 0,
            raw_count: 15,
            untagged_count: 15,
            url: "https://feeds.example/new-untagged.xml",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      // 8-9: actions.configureSourceFilters save succeeds without zeroMatchConfirm when untagged_count > 0
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            count: 0,
            raw_count: 15,
            untagged_count: 15,
            url: "https://feeds.example/new-untagged.xml",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 19, job_id: "job-20" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const addForm = new FormData();
    addForm.set("label", "Sci-Fi List");
    addForm.set("url", "https://feeds.example/untagged.xml");
    addForm.set("lifecycle", "one_time");
    addForm.set("includeGenres", "Science fiction");
    const addResult = await actions.source!({
      request: new Request("http://afterword.test", { method: "POST", body: addForm }),
    } as never);
    expect(addResult).toEqual({
      message:
        "One-time import added; its first scan is queued (25 untagged books queued for catalog verification).",
      delta: {
        sourceUpsert: {
          id: 19,
          name: "Sci-Fi List",
          label: "Sci-Fi List",
          url: "https://feeds.example/untagged.xml",
          enabled: 1,
          kind: "web",
          is_default: 0,
          is_custom: true,
          lifecycle: "one_time",
          filters: { include_genres: ["Science fiction"], exclude_genres: [] },
          last_status: null,
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });

    const emptyForm = new FormData();
    emptyForm.set("label", "Empty Feed");
    emptyForm.set("url", "https://feeds.example/empty.xml");
    emptyForm.set("includeGenres", "Science fiction");
    const emptyResult = (await actions.source!({
      request: new Request("http://afterword.test", { method: "POST", body: emptyForm }),
    } as never)) as { status: number; data: { message: string } };
    expect(emptyResult.status).toBe(400);
    expect(emptyResult.data.message).toBe(
      "No recognizable books were found at that URL.",
    );

    const editForm = new FormData();
    editForm.set("id", "19");
    editForm.set("label", "Sci-Fi List");
    editForm.set("url", "https://feeds.example/new-untagged.xml");
    const editResult = await actions.editSource!({
      request: new Request("http://afterword.test", { method: "POST", body: editForm }),
    } as never);
    expect(editResult).toEqual({
      message:
        "Source updated; a fresh scan is queued (18 untagged books queued for catalog verification). Earlier books stay attributed to this source.",
      job_id: "job-19",
      delta: {
        sourceUpsert: {
          id: 19,
          name: "Sci-Fi List",
          label: "Sci-Fi List",
          url: "https://feeds.example/new-untagged.xml",
          enabled: true,
          kind: "web",
          is_default: false,
          is_custom: true,
          filters: { include_genres: ["Science fiction"], exclude_genres: [] },
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });

    const filterPreviewForm = new FormData();
    filterPreviewForm.set("id", "19");
    filterPreviewForm.set("url", "https://feeds.example/new-untagged.xml");
    filterPreviewForm.set("currentUrl", "https://feeds.example/new-untagged.xml");
    filterPreviewForm.set("includeGenres", "Science fiction");
    filterPreviewForm.set("intent", "preview");
    const filterPreviewResult = await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: filterPreviewForm,
      }),
    } as never);
    expect(filterPreviewResult).toMatchObject({
      message:
        "Preview matched 0 of 15 books directly; 15 untagged books will be verified in catalog audits.",
      sourcePreview: {
        id: 19,
        count: 0,
        rawCount: 15,
        untaggedCount: 15,
      },
    });

    const filterSaveForm = new FormData();
    filterSaveForm.set("id", "19");
    filterSaveForm.set("url", "https://feeds.example/new-untagged.xml");
    filterSaveForm.set("currentUrl", "https://feeds.example/new-untagged.xml");
    filterSaveForm.set("includeGenres", "Science fiction");
    filterSaveForm.set("intent", "save");
    const filterSaveResult = await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: filterSaveForm,
      }),
    } as never);
    expect(filterSaveResult).toEqual({
      message:
        "Source filters updated (15 untagged books queued for catalog verification); a fresh scan is queued.",
      job_id: "job-20",
      delta: {
        sourcePatch: {
          id: 19,
          filters: { include_genres: ["Science fiction"], exclude_genres: [] },
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });
  });

  it("validates Google Books key updates and reports queued metadata refreshes", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: "Google Books rejected the API key (HTTP 400: API key not valid.)",
          }),
          { status: 400, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            saved: true,
            google_books_api_key_set: true,
            validation_status: "deferred",
            validation_warning:
              "Google Books was temporarily unreachable; key saved without live verification.",
            job_ids: { metadata: 10, read_metadata: 11 },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            saved: true,
            google_books_api_key_set: true,
            validation_status: "verified",
            validation_warning: "",
            job_ids: { metadata: 11, read_metadata: 12 },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const badForm = new FormData();
    badForm.set("apiKey", rejectedFixtureApiKey);
    const rejected = (await actions.configureGoogleBooks!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: badForm,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(rejected.status).toBe(400);
    expect(rejected.data.message).toContain("Google Books rejected the API key");

    const deferredForm = new FormData();
    deferredForm.set("apiKey", deferredFixtureApiKey);
    const deferred = await actions.configureGoogleBooks!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: deferredForm,
      }),
    } as never);
    expect(deferred).toEqual({
      message:
        "Google Books was temporarily unreachable; key saved without live verification. Metadata refresh queued.",
      delta: {
        profile: { google_books_api_key_set: true },
      },
      job_ids: ["10", "11"],
    });

    const goodForm = new FormData();
    goodForm.set("apiKey", acceptedFixtureApiKey);
    const accepted = await actions.configureGoogleBooks!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: goodForm,
      }),
    } as never);
    expect(accepted).toEqual({
      message: "Google Books API key verified and saved; metadata refresh queued.",
      delta: {
        profile: { google_books_api_key_set: true },
      },
      job_ids: ["11", "12"],
    });
  });

  it("saves and clears the install-wide Google Books key", async () => {
    const fetchMock = vi.fn().mockImplementation(async (_url, init) => {
      const { clear } = JSON.parse(String(init.body));
      return new Response(
        JSON.stringify({
          saved: true,
          google_books_key_source: clear ? "none" : "install",
          google_books_install_key_set: !clear,
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      );
    });
    vi.stubGlobal("fetch", fetchMock);
    const submit = (body: FormData) =>
      actions.configureInstallGoogleBooks!({
        request: new Request("http://afterword.test", { method: "POST", body }),
      } as never);

    expect(await submit(new FormData())).toMatchObject({ status: 400 });
    expect(fetchMock).not.toHaveBeenCalled();

    const save = new FormData();
    save.set("apiKey", acceptedFixtureApiKey);
    expect(await submit(save)).toEqual({
      message: "Install-wide Google Books key saved.",
      delta: {
        profile: {
          google_books_key_source: "install",
          google_books_install_key_set: true,
          google_books_install_key_unreadable: false,
        },
      },
    });
    expect(String(fetchMock.mock.calls[0][0])).toContain("/admin/google-books-key");

    const clear = new FormData();
    clear.set("clear", "on");
    expect(await submit(clear)).toMatchObject({
      message: "Install-wide Google Books key cleared.",
    });
  });

  it("saves the permanent-source refresh cadence", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ saved: true, interval_hours: 24 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("intervalHours", "24");
    const result = await actions.configureSourceSchedule!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toEqual({
      message: "Permanent sources will be scanned daily (UTC).",
      delta: {
        profile: { source_sync_interval_hours: 24 },
      },
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/sources/schedule",
      expect.objectContaining({
        method: "PUT",
        body: JSON.stringify({ interval_hours: 24 }),
      }),
    );
  });

  it("preserves an existing Librarr key while changing the default format", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({ saved: true }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("url", "http://librarr:5050");
    body.set("apiKey", "");
    body.set("mediaType", "ebook");
    const result = await actions.configureLibrar!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toEqual({
      message: "Librarr connection saved for ebooks.",
      delta: {
        profile: {
          librarr_url: "http://librarr:5050",
          librar_url: "http://librarr:5050",
          librarr_media_type: "ebook",
        },
      },
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe("http://127.0.0.1:8000/api/settings");
    expect(fetchMock.mock.calls[0][0]).not.toContain("/api/overview");
    const request = fetchMock.mock.calls[0][1] as RequestInit;
    expect(JSON.parse(String(request.body))).toEqual({
      librarr_url: "http://librarr:5050",
      librarr_api_key: "",
      librarr_media_type: "ebook",
    });
  });

  it("queues an embedding rebuild and waits for its background job", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ job_id: "job-123" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "complete",
            error: null,
            result: '{"embeddings":8}',
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);
    const result = await actions.rebuildEmbeddings!({} as never);
    expect(result).toEqual({
      message: "Embeddings rebuilt and recommendations refreshed.",
      reloadWorkspace: true,
    });
    expect(fetchMock.mock.calls[0][0]).toBe(
      "http://127.0.0.1:8000/api/embeddings/rebuild",
    );
    expect(fetchMock.mock.calls[1][0]).toBe(
      "http://127.0.0.1:8000/api/jobs/job-123",
    );
  });

  it("returns 502 when an embedding rebuild job fails or throws", async () => {
    vi.useFakeTimers();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ job_id: "job-fail-1" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "failed",
            error: "Embedder unreachable.",
            result: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ job_id: "job-fail-2" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "failed",
            error: null,
            result: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockRejectedValueOnce(new Error("Connection refused"));
    vi.stubGlobal("fetch", fetchMock);

    const firstPromise = actions.rebuildEmbeddings!({} as never);
    await vi.advanceTimersByTimeAsync(500);
    await expect(firstPromise).resolves.toMatchObject({
      status: 502,
      data: { message: "Embedder unreachable.", error: true },
    });

    const secondPromise = actions.rebuildEmbeddings!({} as never);
    await vi.advanceTimersByTimeAsync(500);
    await expect(secondPromise).resolves.toMatchObject({
      status: 502,
      data: { message: "Embedding rebuild failed.", error: true },
    });

    await expect(actions.rebuildEmbeddings!({} as never)).resolves.toMatchObject({
      status: 502,
      data: { message: "Bookward's recommendation engine is unavailable.", error: true },
    });
  });

  it("stops polling an embedding rebuild after 20 attempts and reports it running", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url.endsWith("/api/embeddings/rebuild")) {
        return Promise.resolve(
          new Response(JSON.stringify({ job_id: "job-1234567890" }), {
            status: 200,
            headers: { "content-type": "application/json" },
          }),
        );
      }
      return Promise.resolve(
        new Response(
          JSON.stringify({ status: "running", error: null, result: null }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    const pending = actions.rebuildEmbeddings!({} as never);
    await vi.advanceTimersByTimeAsync(20 * 500);
    const result = await pending;

    expect(result).toEqual({
      message: "Embedding rebuild is still running (job-1234).",
      job_id: "job-1234567890",
      pending: true,
      reloadWorkspace: false,
    });
    expect(fetchMock).toHaveBeenCalledTimes(21);
  });

  it("queues a sync job and waits for completion", async () => {
    vi.useFakeTimers();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ job_id: "sync-123" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "complete",
            error: null,
            result: '{"errors":[]}',
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const pending = actions.runSync!({} as never);
    await vi.advanceTimersByTimeAsync(500);
    const result = await pending;

    expect(result).toEqual({
      message: "Sources scanned and recommendations refreshed.",
      reloadWorkspace: true,
    });
    expect(fetchMock.mock.calls[0][0]).toBe(
      "http://127.0.0.1:8000/api/sync",
    );
    expect(fetchMock.mock.calls[1][0]).toBe(
      "http://127.0.0.1:8000/api/jobs/sync-123",
    );
  });

  it("reports singular and plural source error counts when a sync completes with errors", async () => {
    vi.useFakeTimers();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ job_id: "sync-err-1" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "complete",
            error: null,
            result: JSON.stringify({ errors: ["Feed timed out"] }),
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ job_id: "sync-err-2" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "complete",
            error: null,
            result: JSON.stringify({ errors: ["Feed timed out", "404 Not Found"] }),
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const singlePromise = actions.runSync!({} as never);
    await vi.advanceTimersByTimeAsync(500);
    await expect(singlePromise).resolves.toEqual({
      message: "Sources refreshed with 1 source needing attention.",
      reloadWorkspace: true,
    });

    const multiPromise = actions.runSync!({} as never);
    await vi.advanceTimersByTimeAsync(500);
    await expect(multiPromise).resolves.toEqual({
      message: "Sources refreshed with 2 sources needing attention.",
      reloadWorkspace: true,
    });
  });

  it("ignores malformed JSON in a completed sync job result", async () => {
    vi.useFakeTimers();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ job_id: "sync-bad-json" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "complete",
            error: null,
            result: "{not-valid-json",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const pending = actions.runSync!({} as never);
    await vi.advanceTimersByTimeAsync(500);
    await expect(pending).resolves.toEqual({
      message: "Sources scanned and recommendations refreshed.",
      reloadWorkspace: true,
    });
  });

  it("returns 502 when a sync job fails or throws", async () => {
    vi.useFakeTimers();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ job_id: "sync-fail-1" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "failed",
            error: "Database locked.",
            result: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ job_id: "sync-fail-2" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "failed",
            error: null,
            result: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockRejectedValueOnce(new Error("Sync unreachable"));
    vi.stubGlobal("fetch", fetchMock);

    const firstPromise = actions.runSync!({} as never);
    await vi.advanceTimersByTimeAsync(500);
    await expect(firstPromise).resolves.toMatchObject({
      status: 502,
      data: { message: "Database locked.", error: true },
    });

    const secondPromise = actions.runSync!({} as never);
    await vi.advanceTimersByTimeAsync(500);
    await expect(secondPromise).resolves.toMatchObject({
      status: 502,
      data: { message: "Recommendation refresh failed.", error: true },
    });

    await expect(actions.runSync!({} as never)).resolves.toMatchObject({
      status: 502,
      data: { message: "Bookward's recommendation engine is unavailable.", error: true },
    });
  });

  it("stops polling a sync job after 20 attempts and reports it running", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn().mockImplementation((url: string) => {
      if (url.endsWith("/api/sync")) {
        return Promise.resolve(
          new Response(JSON.stringify({ job_id: "sync-123456" }), {
            status: 200,
            headers: { "content-type": "application/json" },
          }),
        );
      }
      return Promise.resolve(
        new Response(
          JSON.stringify({ status: "running", error: null, result: null }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    const pending = actions.runSync!({} as never);
    await vi.advanceTimersByTimeAsync(20 * 500);
    const result = await pending;

    expect(result).toEqual({
      message: "Refresh is still running (sync-123).",
      job_id: "sync-123456",
      pending: true,
      reloadWorkspace: false,
    });
    expect(fetchMock).toHaveBeenCalledTimes(21);
  });

  it("follows followup_job_id continuations before reporting completion and bounds total attempts", async () => {
    vi.useFakeTimers();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ job_id: "sync-initial-1" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "complete",
            error: null,
            result: JSON.stringify({
              collected: 1,
              followup_job_id: "sync-continuation-2",
            }),
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "running",
            error: null,
            result: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "complete",
            error: null,
            result: JSON.stringify({ collected: 4, errors: [] }),
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const completedPromise = actions.runSync!({} as never);
    await vi.advanceTimersByTimeAsync(3 * 500);
    await expect(completedPromise).resolves.toEqual({
      message: "Sources scanned and recommendations refreshed.",
      reloadWorkspace: true,
    });
    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      "http://127.0.0.1:8000/api/sync",
      "http://127.0.0.1:8000/api/jobs/sync-initial-1",
      "http://127.0.0.1:8000/api/jobs/sync-continuation-2",
      "http://127.0.0.1:8000/api/jobs/sync-continuation-2",
    ]);

    // When the chained continuation is still running after 20 total attempts, return the continuation job_id:
    let jobPolls = 0;
    const timeoutFetch = vi.fn().mockImplementation((url: string) => {
      if (url.endsWith("/api/embeddings/rebuild")) {
        return Promise.resolve(
          new Response(JSON.stringify({ job_id: "reb-first-1111" }), {
            status: 200,
            headers: { "content-type": "application/json" },
          }),
        );
      }
      jobPolls += 1;
      if (url.endsWith("/api/jobs/reb-first-1111")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              status: "complete",
              error: null,
              result: JSON.stringify({
                embeddings: 5,
                followup_job_id: "reb-next-2222",
              }),
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          ),
        );
      }
      return Promise.resolve(
        new Response(
          JSON.stringify({ status: "running", error: null, result: null }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    });
    vi.stubGlobal("fetch", timeoutFetch);

    const timeoutPromise = actions.rebuildEmbeddings!({} as never);
    await vi.advanceTimersByTimeAsync(20 * 500);
    await expect(timeoutPromise).resolves.toEqual({
      message: "Embedding rebuild is still running (reb-next).",
      job_id: "reb-next-2222",
      pending: true,
      reloadWorkspace: false,
    });
    expect(jobPolls).toBe(20);
  });

  it("persists digest timing and channel settings without sending blank secrets", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ saved: true }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("enabled", "on");
    body.append("channels", "discord");
    body.append("channels", "email");
    body.set("day", "2");
    body.set("time", "08:30");
    body.set("timezone", "America/Phoenix");
    body.set("minimumScore", "84");
    body.set("maximumBooks", "6");
    body.set("onlyNew", "on");
    body.set("appUrl", "https://afterword.example");
    body.set("emailTo", "reader@example.com");
    body.set("emailFrom", "afterword@example.com");
    body.set("smtpHost", "smtp.example.com");
    body.set("smtpPort", "587");
    body.set("smtpSecurity", "starttls");
    const result = await actions.configureDigest!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toEqual({ message: "Weekly digest settings saved." });
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/digest/settings",
      expect.objectContaining({
        method: "PUT",
        body: expect.not.stringContaining("discord_webhook_url"),
      }),
    );
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toMatchObject({
      enabled: true,
      channels: ["discord", "email"],
      day: 2,
      minimum_score: 84,
      maximum_books: 6,
      filter_preset_id: "",
      smtp_security: "starttls",
    });
  });

  it("forwards a selected Discover saved view filterPresetId in configureDigest", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          saved: true,
          digest: {
            enabled: true,
            channels: ["email"],
            day: 2,
            time: "09:00",
            timezone: "America/Phoenix",
            minimum_score: 80,
            maximum_books: 5,
            only_new: true,
            filter_preset_id: "upcoming-by-read-authors",
            filter_preset_name: "Upcoming by read authors",
            filter_preset_missing: false,
            app_url: "https://books.example.com",
            discord_webhook_set: false,
            email_to: "reader@example.com",
            email_from: "bookward@example.com",
            smtp_host: "smtp.example.com",
            smtp_port: 587,
            smtp_security: "starttls",
            smtp_username_set: false,
            smtp_password_set: false,
          },
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const body = new FormData();
    body.set("enabled", "on");
    body.append("channels", "email");
    body.set("day", "2");
    body.set("time", "09:00");
    body.set("timezone", "America/Phoenix");
    body.set("minimumScore", "80");
    body.set("maximumBooks", "5");
    body.set("onlyNew", "on");
    body.set("filterPresetId", "upcoming-by-read-authors");
    body.set("appUrl", "https://books.example.com");
    body.set("emailTo", "reader@example.com");
    body.set("emailFrom", "bookward@example.com");
    body.set("smtpHost", "smtp.example.com");
    body.set("smtpPort", "587");
    body.set("smtpSecurity", "starttls");

    const result = await actions.configureDigest!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toMatchObject({
      message: "Weekly digest settings saved.",
      delta: {
        profile: {
          digest: {
            filter_preset_id: "upcoming-by-read-authors",
            filter_preset_name: "Upcoming by read authors",
            filter_preset_missing: false,
          },
        },
      },
    });
    expect(
      JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body)),
    ).toMatchObject({
      filter_preset_id: "upcoming-by-read-authors",
    });
  });

  it("retries a digest delivery when given a valid delivery UUID", async () => {
    const deliveryId = "550e8400-e29b-41d4-a716-446655440000";
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ job_id: "job-456" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "complete",
            error: null,
            result: '{"status":"sent"}',
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const body = new FormData();
    body.set("id", deliveryId);
    const result = await actions.retryDigest!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({ message: "Digest delivery sent." });
    expect(fetchMock).toHaveBeenCalledWith(
      `http://127.0.0.1:8000/api/digest/deliveries/${deliveryId}/retry`,
      expect.objectContaining({
        method: "POST",
        body: "{}",
      }),
    );
    expect(fetchMock.mock.calls[1][0]).toBe(
      "http://127.0.0.1:8000/api/jobs/job-456",
    );
  });

  it("rejects an invalid delivery UUID in retryDigest without contacting the engine", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    for (const invalidId of [
      "not-a-uuid",
      "",
      null,
      new File(["550e8400-e29b-41d4-a716-446655440000"], "id.txt"),
    ]) {
      const body = new FormData();
      if (invalidId !== null) body.set("id", invalidId);

      const result = await actions.retryDigest!({
        request: new Request("http://afterword.test", { method: "POST", body }),
      } as never);

      expect(result).toMatchObject({
        status: 400,
        data: { message: "Invalid delivery.", error: true },
      });
    }

    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("shortlists a selected digest batch in one engine call", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ updated: 2 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.append("ids", "7");
    body.append("ids", "8");
    const result = await actions.shortlistBulk!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toEqual({
      message: "2 books added to your shortlist.",
      delta: {
        books: [
          { id: 7, status: "saved" },
          { id: 8, status: "saved" },
        ],
      },
    });
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      ids: [7, 8],
      action: "save",
    });
  });

  it("attaches recommendation_run_id only to recommended discovery books on overview load", async () => {
    const overview = {
      recommendation_run_id: "run-discover-only",
      recommendations_has_more: false,
      recommendations: [
        {
          id: 1,
          title: "Discovery Pick",
          author: "Author A",
          description: "",
          cover_url: "",
          source_url: "",
          release_date: null,
          date_kind: "unknown",
          genres: [],
          score: 92,
          metadata_confidence: 1,
          explanation: ["Strong match"],
          status: "recommended",
          source_name: "Demo",
        },
        {
          id: 2,
          title: "Shortlisted Pick",
          author: "Author B",
          description: "",
          cover_url: "",
          source_url: "",
          release_date: null,
          date_kind: "unknown",
          genres: [],
          score: 88,
          metadata_confidence: 1,
          explanation: ["Saved earlier"],
          status: "saved",
          source_name: "Demo",
        },
      ],
      decisions: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        source_sync_interval_hours: 24,
        digest: {},
      },
    };
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(
        () =>
          new Response(JSON.stringify(overview), {
            status: 200,
            headers: { "content-type": "application/json" },
          }),
      ),
    );
    const result = (await load({
      url: new URL("http://afterword.test/"),
      locals: { user: null },
    } as never)) as {
      recommendations_has_more: boolean;
      books: Array<{ id: number; status: string; recommendation_run_id: string }>;
    };
    expect(result.recommendations_has_more).toBe(false);
    expect(result.books).toEqual([
      expect.objectContaining({
        id: 1,
        status: "recommended",
        recommendation_run_id: "run-discover-only",
      }),
      expect.objectContaining({
        id: 2,
        status: "saved",
        recommendation_run_id: "",
      }),
    ]);
  });

  it("throws HTTP 503 without contacting the engine when hooks report an outage", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    await expect(
      load({
        url: new URL("http://afterword.test/"),
        locals: { engineUnavailable: true },
      } as never),
    ).rejects.toMatchObject({
      status: 503,
      body: { message: "Bookward's recommendation engine is unavailable." },
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("throws HTTP 503 without leaking internal error paths when overview fails", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockRejectedValue(new Error("sqlite3.OperationalError: /tmp/secret/engine.db")),
    );

    let caught: unknown;
    try {
      await load({
        url: new URL("http://afterword.test/"),
        locals: { user: undefined },
      } as never);
    } catch (error) {
      caught = error;
    }

    expect(caught).toMatchObject({
      status: 503,
      body: { message: "Bookward's recommendation engine is unavailable." },
    });
    expect(JSON.stringify(caught)).not.toContain("engine.db");
  });

  it("renames a custom source without running preview when its URL is unchanged", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify([
            {
              id: 14,
              name: "goodreads.com",
              url: "https://books.example/feed.xml",
              enabled: 1,
              kind: "web",
              is_default: 0,
              is_custom: true,
              lifecycle: "permanent",
              filters: { include_genres: ["Sci-Fi"], exclude_genres: [] },
              last_status: "ok:4",
              last_scanned_at: "2026-10-01T00:00:00Z",
            },
          ]),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 14,
            name: "Sci-Fi Shelf",
            url: "https://books.example/feed.xml",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const body = new FormData();
    body.set("id", "14");
    body.set("label", "Sci-Fi Shelf");
    body.set("url", "https://books.example/feed.xml");
    const result = await actions.editSource!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message: "Source updated.",
      delta: {
        sourceUpsert: {
          id: 14,
          name: "Sci-Fi Shelf",
          label: "Sci-Fi Shelf",
          url: "https://books.example/feed.xml",
          enabled: 1,
          kind: "web",
          is_default: 0,
          is_custom: true,
          lifecycle: "permanent",
          filters: { include_genres: ["Sci-Fi"], exclude_genres: [] },
          last_status: "ok:4",
          last_scanned_at: "2026-10-01T00:00:00Z",
        },
      },
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0][0]).toBe("http://127.0.0.1:8000/api/sources");
    expect(fetchMock.mock.calls[1][0]).toBe("http://127.0.0.1:8000/api/sources/14");
    expect(JSON.parse(String((fetchMock.mock.calls[1][1] as RequestInit).body))).toEqual({
      name: "Sci-Fi Shelf",
    });
  });

  it("previews a changed custom source URL before saving it", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify([
            {
              id: 14,
              name: "goodreads.com",
              url: "https://books.example/old.xml",
              enabled: 1,
              kind: "web",
              is_default: 0,
              is_custom: true,
              lifecycle: "permanent",
              filters: { include_genres: ["Fantasy"], exclude_genres: ["Horror"] },
              last_status: "error:404",
              last_scanned_at: null,
            },
          ]),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ count: 3 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 14,
            name: "Moved Fantasy Feed",
            url: "https://books.example/new.xml",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const body = new FormData();
    body.set("id", "14");
    body.set("label", "Moved Fantasy Feed");
    body.set("url", "https://books.example/new.xml");
    const result = await actions.editSource!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message:
        "Source updated; a fresh scan is queued (3 books detected). Earlier books stay attributed to this source.",
      delta: {
        sourceUpsert: {
          id: 14,
          name: "Moved Fantasy Feed",
          label: "Moved Fantasy Feed",
          url: "https://books.example/new.xml",
          enabled: 1,
          kind: "web",
          is_default: 0,
          is_custom: true,
          lifecycle: "permanent",
          filters: { include_genres: ["Fantasy"], exclude_genres: ["Horror"] },
          last_status: "error:404",
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });
    expect(fetchMock.mock.calls[1][0]).toBe(
      "http://127.0.0.1:8000/api/sources/preview",
    );
    expect(JSON.parse(String((fetchMock.mock.calls[1][1] as RequestInit).body))).toEqual({
      url: "https://books.example/new.xml",
      filters: { include_genres: ["Fantasy"], exclude_genres: ["Horror"] },
    });
    expect(fetchMock.mock.calls[2][0]).toBe("http://127.0.0.1:8000/api/sources/14");
    expect(JSON.parse(String((fetchMock.mock.calls[2][1] as RequestInit).body))).toEqual({
      name: "Moved Fantasy Feed",
      url: "https://books.example/new.xml",
    });
  });

  it("forwards canonical preview.url when editing a custom source to a homepage and rejects canonical collisions", async () => {
    const sourcesPayload = [
      {
        id: 14,
        name: "Old Feed",
        url: "https://books.example/old.xml",
        enabled: 1,
        kind: "web",
        is_default: 0,
        is_custom: true,
        lifecycle: "permanent",
        filters: { include_genres: [], exclude_genres: [] },
        last_status: "ok:2",
        last_scanned_at: "2026-03-01T00:00:00Z",
      },
      {
        id: 15,
        name: "Existing Atom Feed",
        url: "https://feeds.existing.example/books.atom",
        enabled: 1,
        kind: "web",
        is_default: 0,
        is_custom: true,
        lifecycle: "permanent",
        filters: { include_genres: [], exclude_genres: [] },
        last_status: "ok:5",
        last_scanned_at: "2026-03-01T00:00:00Z",
      },
    ];
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify(sourcesPayload), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            count: 4,
            url: "https://feeds.bookdispatches.example/books.atom",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 14,
            name: "Book Dispatches",
            url: "https://feeds.bookdispatches.example/books.atom",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify(sourcesPayload), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            count: 5,
            url: "https://feeds.existing.example/books.atom",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const body = new FormData();
    body.set("id", "14");
    body.set("label", "Book Dispatches");
    body.set("url", "https://www.bookdispatches.example");
    const updated = await actions.editSource!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(updated).toEqual({
      message:
        "Source updated; a fresh scan is queued (4 books detected). Earlier books stay attributed to this source.",
      delta: {
        sourceUpsert: {
          id: 14,
          name: "Book Dispatches",
          label: "Book Dispatches",
          url: "https://feeds.bookdispatches.example/books.atom",
          enabled: 1,
          kind: "web",
          is_default: 0,
          is_custom: true,
          lifecycle: "permanent",
          filters: { include_genres: [], exclude_genres: [] },
          last_status: "ok:2",
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });
    expect(fetchMock.mock.calls[2][0]).toBe("http://127.0.0.1:8000/api/sources/14");
    expect(
      JSON.parse(String((fetchMock.mock.calls[2][1] as RequestInit).body)),
    ).toEqual({
      name: "Book Dispatches",
      url: "https://feeds.bookdispatches.example/books.atom",
    });

    const conflictBody = new FormData();
    conflictBody.set("id", "14");
    conflictBody.set("label", "Duplicate Homepage");
    conflictBody.set("url", "https://www.existing.example");
    const conflict = await actions.editSource!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: conflictBody,
      }),
    } as never);
    expect(conflict).toMatchObject({
      status: 409,
      data: {
        error: true,
        message: "A source with that URL already exists.",
        editSource: {
          id: 14,
          label: "Duplicate Homepage",
          url: "https://www.existing.example",
        },
      },
    });
    expect(fetchMock).toHaveBeenCalledTimes(5);
  });

  it("forwards one_time lifecycle to source preview when editing a one-time source URL", async () => {
    const sourcesPayload = [
      {
        id: 14,
        name: "Spring Reading List",
        url: "https://books.example/spring-2026",
        enabled: 1,
        kind: "web",
        is_default: 0,
        is_custom: true,
        lifecycle: "one_time",
        filters: { include_genres: ["Fantasy"], exclude_genres: [] },
        last_status: "ok:2",
        last_scanned_at: "2026-03-01T00:00:00Z",
      },
      {
        id: 15,
        name: "Site Main Feed",
        url: "https://books.example/feed.xml",
        enabled: 1,
        kind: "web",
        is_default: 0,
        is_custom: true,
        lifecycle: "permanent",
        filters: { include_genres: [], exclude_genres: [] },
        last_status: "ok:5",
        last_scanned_at: "2026-03-01T00:00:00Z",
      },
    ];
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify(sourcesPayload), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            count: 2,
            url: "https://books.example/summer-2026",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 14,
            name: "Summer Reading List",
            url: "https://books.example/summer-2026",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const body = new FormData();
    body.set("id", "14");
    body.set("label", "Summer Reading List");
    body.set("url", "https://books.example/summer-2026");
    const result = await actions.editSource!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message:
        "Source updated; a fresh scan is queued (2 books detected). Earlier books stay attributed to this source.",
      delta: {
        sourceUpsert: {
          id: 14,
          name: "Summer Reading List",
          label: "Summer Reading List",
          url: "https://books.example/summer-2026",
          enabled: 1,
          kind: "web",
          is_default: 0,
          is_custom: true,
          lifecycle: "one_time",
          filters: { include_genres: ["Fantasy"], exclude_genres: [] },
          last_status: "ok:2",
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });
    expect(fetchMock.mock.calls[1][0]).toBe(
      "http://127.0.0.1:8000/api/sources/preview",
    );
    expect(
      JSON.parse(String((fetchMock.mock.calls[1][1] as RequestInit).body)),
    ).toEqual({
      url: "https://books.example/summer-2026",
      filters: { include_genres: ["Fantasy"], exclude_genres: [] },
      lifecycle: "one_time",
    });
    expect(fetchMock.mock.calls[2][0]).toBe("http://127.0.0.1:8000/api/sources/14");
    expect(
      JSON.parse(String((fetchMock.mock.calls[2][1] as RequestInit).body)),
    ).toEqual({
      name: "Summer Reading List",
      url: "https://books.example/summer-2026",
    });
  });

  it("preserves user input when custom source validation, conflict, or preview fails", async () => {
    const invalidBody = new FormData();
    invalidBody.set("id", "14");
    invalidBody.set("label", "A");
    invalidBody.set("url", "not-a-url");
    const invalidResult = await actions.editSource!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: invalidBody,
      }),
    } as never);
    expect(invalidResult).toMatchObject({
      status: 400,
      data: {
        error: true,
        message: "Add a valid name and public URL.",
        editSource: { id: 14, label: "A", url: "not-a-url" },
      },
    });

    const sourcesPayload = [
      {
        id: 14,
        name: "Feed A",
        url: "https://books.example/a.xml",
        enabled: 1,
        kind: "web",
        is_default: 0,
        is_custom: true,
        lifecycle: "permanent",
        filters: { include_genres: [], exclude_genres: [] },
        last_status: null,
        last_scanned_at: null,
      },
      {
        id: 15,
        name: "Feed B",
        url: "https://books.example/b.xml",
        enabled: 1,
        kind: "web",
        is_default: 0,
        is_custom: true,
        lifecycle: "permanent",
        filters: { include_genres: [], exclude_genres: [] },
        last_status: null,
        last_scanned_at: null,
      },
    ];
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify(sourcesPayload), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify(sourcesPayload), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ count: 0 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const duplicateBody = new FormData();
    duplicateBody.set("id", "14");
    duplicateBody.set("label", "Feed A Renamed");
    duplicateBody.set("url", "https://books.example/b.xml");
    const duplicateResult = await actions.editSource!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: duplicateBody,
      }),
    } as never);
    expect(duplicateResult).toMatchObject({
      status: 409,
      data: {
        error: true,
        message: "A source with that URL already exists.",
        editSource: {
          id: 14,
          label: "Feed A Renamed",
          url: "https://books.example/b.xml",
        },
      },
    });

    const emptyPreviewBody = new FormData();
    emptyPreviewBody.set("id", "14");
    emptyPreviewBody.set("label", "Feed A Empty");
    emptyPreviewBody.set("url", "https://books.example/empty.xml");
    const emptyPreviewResult = await actions.editSource!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: emptyPreviewBody,
      }),
    } as never);
    expect(emptyPreviewResult).toMatchObject({
      status: 400,
      data: {
        error: true,
        message: "No recognizable books were found at that URL.",
        editSource: {
          id: 14,
          label: "Feed A Empty",
          url: "https://books.example/empty.xml",
        },
      },
    });
  });

  it("switches source lifecycle in both directions and queues single-source refreshes", async () => {
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(JSON.stringify({ id: 14, job_id: "job-source-14" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const toOneTime = new FormData();
    toOneTime.set("id", "14");
    toOneTime.set("lifecycle", "one_time");
    await expect(
      actions.switchSourceLifecycle!({
        request: new Request("http://afterword.test", {
          method: "POST",
          body: toOneTime,
        }),
      } as never),
    ).resolves.toEqual({
      message: "Source changed to a one-time import; a fresh scan is queued.",
      job_id: "job-source-14",
      delta: {
        sourcePatch: {
          id: 14,
          lifecycle: "one_time",
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });

    const toPermanent = new FormData();
    toPermanent.set("id", "14");
    toPermanent.set("lifecycle", "permanent");
    await expect(
      actions.switchSourceLifecycle!({
        request: new Request("http://afterword.test", {
          method: "POST",
          body: toPermanent,
        }),
      } as never),
    ).resolves.toEqual({
      message: "Source restored to a permanent feed; a fresh scan is queued.",
      job_id: "job-source-14",
      delta: {
        sourcePatch: {
          id: 14,
          lifecycle: "permanent",
        },
      },
    });

    const refresh = new FormData();
    refresh.set("id", "14");
    await expect(
      actions.refreshSource!({
        request: new Request("http://afterword.test", {
          method: "POST",
          body: refresh,
        }),
      } as never),
    ).resolves.toEqual({
      message: "Source refresh queued.",
      job_id: "job-source-14",
      delta: {
        sourcePatch: { id: 14 },
      },
    });

    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      lifecycle: "one_time",
    });
    expect(JSON.parse(String((fetchMock.mock.calls[1][1] as RequestInit).body))).toEqual({
      lifecycle: "permanent",
    });
    expect(fetchMock.mock.calls[2][0]).toBe(
      "http://127.0.0.1:8000/api/sources/14/refresh",
    );
  });

  it("hydrates full Digest Review picks beyond the initial 24 Discover page and exposes full-pool genres", async () => {
    const overview = {
      recommendation_run_id: "",
      recommendations_has_more: true,
      recommendation_genres: ["Fantasy", "Xenolinguistics"],
      decision_genres: ["Historical Fiction", "Solarpunk"],
      recommendations: [
        {
          id: 1,
          recommendation_run_id: "",
          title: "Top Ranked Pick",
          author: "Writer One",
          description: "In page one",
          cover_url: "https://covers.example/1.jpg",
          source_url: "https://books.example/1",
          release_date: "2026-09-01",
          date_kind: "day",
          genres: ["Fantasy"],
          score: 91,
          explanation: ["Base match"],
          status: "recommended",
          source_name: "Feed A",
        },
      ],
      decisions: [],
      decisions_has_more: false,
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };
    const digestReviewPayload = {
      period: "2026-W39",
      ids: [1, 30],
      found: true,
      recommendation_run_id: "run-digest-2026w39",
      items: [
        {
          ...overview.recommendations[0],
          score: 95,
          explanation: ["Strong match"],
          recommendation_run_id: "run-digest-2026w39",
        },
        {
          id: 30,
          recommendation_run_id: "run-digest-2026w39",
          title: "Rank Thirty Digest Gem",
          author: "Writer Thirty",
          description: "Ranked below page one",
          cover_url: "https://covers.example/30.jpg",
          source_url: "https://books.example/30",
          release_date: "2026-09-15",
          date_kind: "day",
          genres: ["Xenolinguistics"],
          score: 88,
          explanation: ["Digest standout"],
          status: "recommended",
          source_name: "Feed B",
        },
      ],
    };
    const fetchMock = vi.fn().mockImplementation((input: string | URL) => {
      const url = String(input);
      if (url.includes("/api/digest/review")) {
        return new Response(JSON.stringify(digestReviewPayload), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(JSON.stringify(overview), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = (await load({
      url: new URL("http://afterword.test/?view=discover&digest=1&digest_period=2026-W39"),
      locals: { user: null },
    } as never)) as {
      recommendations_has_more: boolean;
      recommendation_genres: string[];
      decision_genres: string[];
      digestReview: {
        requested: boolean;
        stale: boolean;
        period: string | null;
        ids: number[];
        books: Array<{ id: number; title: string; recommendation_run_id?: string | null }>;
      };
    };

    expect(result.recommendations_has_more).toBe(true);
    expect(result.recommendation_genres).toEqual(["Fantasy", "Xenolinguistics"]);
    expect(result.decision_genres).toEqual(["Historical Fiction", "Solarpunk"]);
    expect(result.digestReview.requested).toBe(true);
    expect(result.digestReview.ids).toEqual([1, 30]);
    expect(result.digestReview.books).toEqual([
      expect.objectContaining({
        id: 1,
        title: "Top Ranked Pick",
        score: 95,
        recommendation_run_id: "run-digest-2026w39",
      }),
      expect.objectContaining({
        id: 30,
        title: "Rank Thirty Digest Gem",
        score: 88,
        recommendation_run_id: "run-digest-2026w39",
      }),
    ]);
    const overviewCall = fetchMock.mock.calls.find(([input]) =>
      String(input).includes("/api/overview"),
    );
    expect(String(overviewCall?.[0])).toContain(
      "/api/overview?recommendation_limit=24&decision_limit=24&view=discover&track_recommendations=false",
    );
    expect(
      fetchMock.mock.calls.some(([input]) => String(input).endsWith("/api/backups")),
    ).toBe(false);
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).endsWith("/api/candidates/quality"),
      ),
    ).toBe(false);
  });

  it("disables impression tracking when loading Settings or submitting Settings form actions", async () => {
    const overview = {
      recommendation_run_id: "",
      recommendations: [],
      decisions: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        source_sync_interval_hours: 24,
        digest: {},
      },
    };
    const fetchMock = vi.fn().mockImplementation(
      () =>
        new Response(JSON.stringify(overview), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await load({
      url: new URL("http://afterword.test/?view=settings"),
      locals: { user: null },
    } as never);
    expect(fetchMock.mock.calls[0][0]).toContain("view=settings");

    // Invalidated data reload with explicit ?view=discover tracks impressions; ?view=saved scopes to saved without Discover tracking.
    fetchMock.mockClear();
    await load({
      url: new URL("http://afterword.test/?view=discover"),
      request: new Request(
        "http://afterword.test/__data.json?view=discover&x-sveltekit-invalidated=11",
      ),
      locals: { user: null },
    } as never);
    expect(fetchMock.mock.calls[0][0]).toContain("view=discover");
    expect(fetchMock.mock.calls[0][0]).not.toContain("track_impressions=false");

    fetchMock.mockClear();
    await load({
      url: new URL("http://afterword.test/?view=saved"),
      request: new Request(
        "http://afterword.test/__data.json?view=saved&x-sveltekit-invalidated=11",
      ),
      locals: { user: null },
    } as never);
    expect(fetchMock.mock.calls[0][0]).toContain("view=saved");

    // Non-JS POST form submissions read explicit view from FormData (discover vs settings).
    fetchMock.mockClear();
    const settingsForm = new FormData();
    settingsForm.set("view", "settings");
    await load({
      url: new URL("http://afterword.test/?/configureEmbeddings"),
      request: new Request("http://afterword.test/?/configureEmbeddings", {
        method: "POST",
        body: settingsForm,
      }),
      locals: { user: null },
    } as never);
    expect(fetchMock.mock.calls[0][0]).toContain("view=settings");

    fetchMock.mockClear();
    const discoverForm = new FormData();
    discoverForm.set("view", "discover");
    await load({
      url: new URL("http://afterword.test/?/decide"),
      request: new Request("http://afterword.test/?/decide", {
        method: "POST",
        body: discoverForm,
      }),
      locals: { user: null },
    } as never);
    expect(fetchMock.mock.calls[0][0]).toContain("view=discover");
    expect(fetchMock.mock.calls[0][0]).not.toContain("track_impressions=false");
  });

  it("fails closed on POST and x-sveltekit-invalidated loads without an explicit view", async () => {
    const overview = {
      counts: {
        recommended_candidates: 7,
      },
      hydrated: {
        discover: false,
        saved: false,
        decisions: false,
        history: false,
      },
      recommendation_run_id: "",
      recommendations: [],
      decisions: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        source_sync_interval_hours: 24,
        digest: {},
      },
    };
    const fetchMock = vi.fn().mockImplementation(
      () =>
        new Response(JSON.stringify(overview), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const overviewUrlPath = () => {
      const parsed = new URL(String(fetchMock.mock.calls[0][0]));
      return `${parsed.pathname}${parsed.search}`;
    };

    // 1. POST form submission lacking `view` in both query string and FormData fails closed
    // even when Referer points to Discover.
    const formWithoutView = new FormData();
    formWithoutView.set("id", "42");
    formWithoutView.set("status", "saved");
    const postResult = await load({
      url: new URL("http://afterword.test/?/decide"),
      request: new Request("http://afterword.test/?/decide", {
        method: "POST",
        body: formWithoutView,
        headers: { referer: "http://afterword.test/?view=discover" },
      }),
      locals: { user: null },
    } as never);
    expect(overviewUrlPath()).toBe(
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false",
    );
    expect(postResult).toMatchObject({
      hydrated: { discover: true, saved: false, decisions: false, history: false },
      recommendedCandidateCount: 7,
    });

    // 2. POST without a form body and without `view` fails closed.
    fetchMock.mockClear();
    await load({
      url: new URL("http://afterword.test/?/configureEmbeddings"),
      request: new Request("http://afterword.test/?/configureEmbeddings", {
        method: "POST",
        headers: { referer: "http://afterword.test/" },
      }),
      locals: { user: null },
    } as never);
    expect(overviewUrlPath()).toBe(
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false",
    );

    // 3. POST with an unrecognized `view` value fails closed on mutation re-renders.
    fetchMock.mockClear();
    const unknownViewForm = new FormData();
    unknownViewForm.set("view", "unexpected-tab");
    await load({
      url: new URL("http://afterword.test/?/decide"),
      request: new Request("http://afterword.test/?/decide", {
        method: "POST",
        body: unknownViewForm,
      }),
      locals: { user: null },
    } as never);
    expect(overviewUrlPath()).toBe(
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false",
    );

    // 4. x-sveltekit-invalidated on request.url (__data.json) without explicit ?view= fails closed.
    fetchMock.mockClear();
    await load({
      url: new URL("http://afterword.test/"),
      request: new Request(
        "http://afterword.test/__data.json?x-sveltekit-trailing-slash=1&x-sveltekit-invalidated=11",
        { headers: { referer: "http://afterword.test/" } },
      ),
      locals: { user: null },
    } as never);
    expect(overviewUrlPath()).toBe(
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false",
    );

    // 5. x-sveltekit-invalidated directly on load `url` without explicit ?view= fails closed.
    fetchMock.mockClear();
    await load({
      url: new URL("http://afterword.test/?x-sveltekit-invalidated=11"),
      request: new Request("http://afterword.test/?x-sveltekit-invalidated=11"),
      locals: { user: null },
    } as never);
    expect(overviewUrlPath()).toBe(
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false",
    );

    // 6. x-sveltekit-invalidated header without explicit ?view= fails closed.
    fetchMock.mockClear();
    await load({
      url: new URL("http://afterword.test/"),
      request: new Request("http://afterword.test/__data.json", {
        headers: { "x-sveltekit-invalidated": "11", referer: "http://afterword.test/" },
      }),
      locals: { user: null },
    } as never);
    expect(overviewUrlPath()).toBe(
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false",
    );

    // 7. Client data reload (`isDataRequest: true`) on Discover requests metadata-only `view=sources`
    // while keeping `hydrated.discover = true` and propagating `recommendedCandidateCount`.
    fetchMock.mockClear();
    const dataReloadResult = await load({
      url: new URL("http://afterword.test/?view=discover"),
      isDataRequest: true,
      locals: { user: null },
    } as never);
    expect(overviewUrlPath()).toBe(
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false",
    );
    expect(dataReloadResult).toMatchObject({
      recommendation_run_id: "",
      hydrated: { discover: true, saved: false, decisions: false, history: false },
      recommendedCandidateCount: 7,
    });

    // 8. Standard initial GET / without x-sveltekit-invalidated still requests `view=discover`.
    fetchMock.mockClear();
    await load({
      url: new URL("http://afterword.test/"),
      request: new Request("http://afterword.test/"),
      locals: { user: null },
    } as never);
    expect(overviewUrlPath()).toBe(
      "/api/overview?recommendation_limit=24&decision_limit=24&view=discover",
    );
  });

  it("marks unknown digest periods unrequested and returns an empty digestReview.books slice", async () => {
    const overview = {
      recommendations: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };
    const fetchMock = vi.fn().mockImplementation((input: string | URL) => {
      if (String(input).includes("/api/digest/review")) {
        return new Response(
          JSON.stringify({ period: "2026-W52", ids: [], found: false }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(JSON.stringify(overview), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = (await load({
      url: new URL("http://afterword.test/?view=discover&digest=1&digest_period=2026-W52"),
      locals: { user: null },
    } as never)) as {
      digestReview: {
        requested: boolean;
        ids: number[];
        books: unknown[];
      };
    };

    expect(result.digestReview).toEqual({
      requested: false,
      ids: [],
      books: [],
    });
    const overviewCall = fetchMock.mock.calls.find(([input]) =>
      String(input).includes("/api/overview"),
    );
    expect(String(overviewCall?.[0])).toBe(
      "http://127.0.0.1:8000/api/overview?recommendation_limit=24&decision_limit=24&view=discover",
    );
  });

  it("omits empty run_id on shortlist and history decide actions so engine fallback attribution applies", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: 17, status: "rejected", decision_id: 99 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const body = new FormData();
    body.set("id", "17");
    body.set("status", "rejected");
    body.set("run_id", "");

    const result = await actions.decide!({
      request: new Request("http://afterword.test/?/decide&view=saved", {
        method: "POST",
        body,
      }),
    } as never);

    expect(result).toMatchObject({
      message: "Passed on this recommendation.",
      undo_id: 99,
      id: 17,
    });
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/recommendations/17/feedback"),
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ action: "reject" }),
      }),
    );
  });

  it("exposes database storage and evidence quota metrics and compacts storage online", async () => {
    const overview = {
      recommendations: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };
    const backupStatus = {
      enabled: true,
      interval_hours: 24,
      retention_count: 7,
      last_success_at: "2026-11-21T00:00:00+00:00",
      last_error: null,
      next_backup_at: "2026-11-22T00:00:00+00:00",
      backups: [],
      live_size_bytes: 12 * 1024 * 1024,
      reclaimable_bytes: 2 * 1024 * 1024,
      auto_vacuum_mode: "incremental",
      evidence_used_bytes: 64 * 1024 * 1024,
      evidence_quota_bytes: 2 * 1024 * 1024 * 1024,
      evidence_status: "healthy",
    };
    let compactCalls = 0;
    const fetchMock = vi.fn().mockImplementation((input: string) => {
      if (String(input).includes("/api/backups/compact")) {
        compactCalls += 1;
        return Promise.resolve(
          new Response(
            JSON.stringify(
              compactCalls === 1
                ? {
                    reclaimed_bytes: 2 * 1024 * 1024,
                    after_bytes: 10 * 1024 * 1024,
                  }
                : {
                    reclaimed_bytes: 0,
                    after_bytes: 10 * 1024 * 1024,
                  },
            ),
            { status: 200, headers: { "content-type": "application/json" } },
          ),
        );
      }
      if (String(input).includes("/api/backups/evidence-rotation")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ evidence_rotation_enabled: true, status: backupStatus }),
            { status: 200, headers: { "content-type": "application/json" } },
          ),
        );
      }
      if (String(input).includes("/api/backups/retention")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ retention_enabled: false, status: backupStatus }),
            { status: 200, headers: { "content-type": "application/json" } },
          ),
        );
      }
      if (String(input).includes("/api/backups")) {
        return Promise.resolve(
          new Response(JSON.stringify(backupStatus), {
            status: 200,
            headers: { "content-type": "application/json" },
          }),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify(overview), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    const discover = await load({
      url: new URL("http://afterword.test/"),
      locals: { user: null },
    } as never);
    expect(discover?.backupStatus).toBeNull();
    expect(discover?.catalogQuality).toBeNull();
    expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith("/api/candidates/quality"))).toBe(false);
    expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith("/api/backups"))).toBe(false);

    const loaded = (await load({
      url: new URL("http://afterword.test/?view=settings"),
      locals: { user: null },
    } as never)) as {
      backupStatus: typeof backupStatus & {
        retention_enabled?: boolean;
        evidence_rotation_enabled?: boolean;
      };
    };
    expect(loaded.backupStatus.retention_enabled).toBe(false);
    expect(loaded.backupStatus.evidence_rotation_enabled).toBe(false);
    expect(loaded.backupStatus.live_size_bytes).toBe(12 * 1024 * 1024);
    expect(loaded.backupStatus.evidence_used_bytes).toBe(64 * 1024 * 1024);
    expect(loaded.backupStatus.evidence_status).toBe("healthy");

    const compactResult = await actions.compactStorage!({} as never);
    expect(compactResult).toEqual({
      message: "Storage compacted; reclaimed 2.0 MB. Live database: 10.0 MB.",
      delta: {
        backupStatus: {
          live_size_bytes: 10 * 1024 * 1024,
          reclaimable_bytes: 0,
        },
      },
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/backups/compact",
      expect.objectContaining({ method: "POST" }),
    );

    const alreadyCompact = await actions.compactStorage!({} as never);
    expect(alreadyCompact).toEqual({
      message: "Database already compact. Live database: 10.0 MB.",
      delta: {
        backupStatus: {
          live_size_bytes: 10 * 1024 * 1024,
          reclaimable_bytes: 0,
        },
      },
    });

    const pauseForm = new FormData();
    pauseForm.set("enabled", "0");
    const paused = await actions.setStorageRetention!({
      request: new Request("http://afterword.test", { method: "POST", body: pauseForm }),
    } as never);
    expect(paused).toEqual({
      message: "Automatic storage retention paused.",
      delta: { backupStatus },
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/backups/retention",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ enabled: false }),
      }),
    );

    const resumeForm = new FormData();
    resumeForm.set("enabled", "1");
    const resumed = await actions.setStorageRetention!({
      request: new Request("http://afterword.test", { method: "POST", body: resumeForm }),
    } as never);
    expect(resumed).toEqual({
      message: "Automatic storage retention enabled.",
      delta: { backupStatus },
    });

    const rotationForm = new FormData();
    rotationForm.set("enabled", "1");
    const rotationEnabled = await actions.setEvidenceRotation!({
      request: new Request("http://afterword.test", { method: "POST", body: rotationForm }),
    } as never);
    expect(rotationEnabled).toEqual({
      message: "Replay evidence rotation enabled.",
      delta: { backupStatus },
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/backups/evidence-rotation",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ enabled: true }),
      }),
    );
  });

  it("removes a shortlisted or imported book with restore and exposes its undo token", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: 12, status: "recommended", decision_id: 77 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("id", "12");
    body.set("status", "recommended");
    body.set("run_id", "run-shortlist-1");
    const result = await actions.decide!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message: "Returned to Discover.",
      undo_id: 77,
      id: 12,
      undo_label: "restoring this book",
      delta: {
        books: [{ id: 12, status: "recommended" }],
      },
    });
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      action: "restore",
      run_id: "run-shortlist-1",
    });
  });

  it("forwards run_id when importing a shortlisted book to the Librarr wishlist", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: 12, status: "imported", remote_id: "remote-12" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("id", "12");
    body.set("run_id", "run-shortlist-1");
    const result = await actions.importLibrar!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message: "Book added to the Librarr wishlist.",
      delta: {
        books: [{ id: 12, status: "imported" }],
      },
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/recommendations/12/import",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ run_id: "run-shortlist-1" }),
      }),
    );
  });

  it("announces adaptive shortlist removal and exposes status 'new' when a removed book cannot return to Discover", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ id: 12, status: "new", decision_id: 88 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("id", "12");
    body.set("status", "recommended");
    body.set("run_id", "run-shortlist-2");
    const result = await actions.decide!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message: "Removed from your shortlist.",
      status: "new",
      undo_id: 88,
      id: 12,
      undo_label: "removing this book from your shortlist",
      delta: {
        books: [{ id: 12, status: "new" }],
      },
    });
  });

  it("announces when a shortlisted book is already on the Librarr wishlist for the configured format", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          id: 12,
          status: "imported",
          remote_id: "remote-12",
          duplicate: true,
        }),
        {
          status: 200,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("id", "12");
    body.set("media_type", "ebook");
    const result = await actions.importLibrar!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message: "Book is already on the Librarr wishlist for this format.",
      delta: {
        books: [{ id: 12, status: "imported" }],
      },
    });
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      media_type: "ebook",
    });
  });

  it("forwards saved_at from importLibrar into delta.books and omits it when absent or null", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 12,
            status: "imported",
            remote_id: "remote-12",
            saved_at: " 2026-05-01T12:34:56Z ",
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 12,
            status: "imported",
            remote_id: "remote-12",
            duplicate: true,
            saved_at: "2026-05-01T12:34:56Z",
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 15,
            status: "read",
            remote_id: "remote-15",
            saved_at: null,
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const firstBody = new FormData();
    firstBody.set("id", "12");
    const firstResult = await actions.importLibrar!({
      request: new Request("http://afterword.test", { method: "POST", body: firstBody }),
    } as never);
    expect(firstResult).toEqual({
      message: "Book added to the Librarr wishlist.",
      delta: {
        books: [{ id: 12, status: "imported", saved_at: "2026-05-01T12:34:56Z" }],
      },
    });

    const dupBody = new FormData();
    dupBody.set("id", "12");
    const dupResult = await actions.importLibrar!({
      request: new Request("http://afterword.test", { method: "POST", body: dupBody }),
    } as never);
    expect(dupResult).toEqual({
      message: "Book is already on the Librarr wishlist for this format.",
      delta: {
        books: [{ id: 12, status: "imported", saved_at: "2026-05-01T12:34:56Z" }],
      },
    });

    const readBody = new FormData();
    readBody.set("id", "15");
    const readResult = await actions.importLibrar!({
      request: new Request("http://afterword.test", { method: "POST", body: readBody }),
    } as never);
    expect(readResult).toEqual({
      message: "Book added to the Librarr wishlist.",
      delta: {
        books: [{ id: 15, status: "read" }],
      },
    });
  });

  it("returns undone_items alongside delta when undoDecision restores shortlist saved/imported statuses", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 12, status: "imported" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            undone: 2,
            items: [
              { id: 7, status: "saved" },
              { id: 8, status: "imported" },
            ],
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const singleBody = new FormData();
    singleBody.append("id", "12");
    singleBody.append("decision_id", "88");
    const singleResult = await actions.undoDecision!({
      request: new Request("http://afterword.test", { method: "POST", body: singleBody }),
    } as never);
    expect(singleResult).toEqual({
      message: "Decision undone.",
      delta: { books: [{ id: 12, status: "imported" }] },
      undone_items: [{ id: 12, status: "imported" }],
    });

    const bulkBody = new FormData();
    bulkBody.append("id", "7");
    bulkBody.append("decision_id", "21");
    bulkBody.append("id", "8");
    bulkBody.append("decision_id", "22");
    const bulkResult = await actions.undoDecision!({
      request: new Request("http://afterword.test", { method: "POST", body: bulkBody }),
    } as never);
    expect(bulkResult).toEqual({
      message: "Decisions undone.",
      delta: {
        books: [
          { id: 7, status: "saved" },
          { id: 8, status: "imported" },
        ],
      },
      undone_items: [
        { id: 7, status: "saved" },
        { id: 8, status: "imported" },
      ],
    });
  });

  it("forwards a shared run_id and returns batch undo tokens for shortlistBulk", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          updated: 2,
          decisions: [
            { id: 7, decision_id: 21 },
            { id: 8, decision_id: 22 },
          ],
        }),
        {
          status: 200,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("run_id", "run-digest-1");
    body.append("ids", "7");
    body.append("ids", "8");
    const result = await actions.shortlistBulk!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toEqual({
      message: "2 books added to your shortlist.",
      undo_decisions: [
        { id: 7, decision_id: 21 },
        { id: 8, decision_id: 22 },
      ],
      undo_label: "shortlisting 2 books",
      delta: {
        books: [
          { id: 7, status: "saved" },
          { id: 8, status: "saved" },
        ],
      },
    });
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      ids: [7, 8],
      action: "save",
      run_id: "run-digest-1",
    });
  });

  it("forwards per-item run_ids for mixed shortlistBulk selections without dropping valid run attribution", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          updated: 3,
          decisions: [
            { id: 7, decision_id: 31 },
            { id: 30, decision_id: 32 },
            { id: 42, decision_id: 33 },
          ],
        }),
        {
          status: 200,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.append("ids", "7");
    body.append("run_ids", "7:run-digest-a");
    body.append("ids", "30");
    body.append("run_ids", "30:run-digest-b");
    body.append("ids", "42");
    const result = await actions.shortlistBulk!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toEqual({
      message: "3 books added to your shortlist.",
      undo_decisions: [
        { id: 7, decision_id: 31 },
        { id: 30, decision_id: 32 },
        { id: 42, decision_id: 33 },
      ],
      undo_label: "shortlisting 3 books",
      delta: {
        books: [
          { id: 7, status: "saved" },
          { id: 30, status: "saved" },
          { id: 42, status: "saved" },
        ],
      },
    });
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      ids: [7, 30, 42],
      action: "save",
      run_ids: {
        "7": "run-digest-a",
        "30": "run-digest-b",
      },
    });
  });

  it("exposes recovery hold status without a browser dismiss action and forwards confirmed manual backup requests", async () => {
    const overview = {
      recommendations: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };
    const backupStatus = {
      enabled: true,
      interval_hours: 24,
      retention_count: 1,
      recovery_hold: true,
      recovery_hold_at: "2026-11-21T20:00:00+00:00",
      last_success_at: "2026-11-20T19:00:00+00:00",
      last_error: null,
      next_backup_at: null,
      backups: [
        {
          id: "bookward-20261120T190000Z-aaaa1111",
          created_at: "2026-11-20T19:00:00+00:00",
          size_bytes: 65536,
        },
        {
          id: "bookward-20261119T190000Z-bbbb2222",
          created_at: "2026-11-19T19:00:00+00:00",
          size_bytes: 61440,
        },
      ],
    };
    const fetchMock = vi.fn().mockImplementation((input: string) => {
      const payload = input.includes("/api/backups") ? backupStatus : overview;
      return Promise.resolve(
        new Response(JSON.stringify(payload), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    const loaded = (await load({
      url: new URL("http://afterword.test/?view=settings"),
      locals: { user: null },
    } as never)) as {
      backupStatus: typeof backupStatus;
    };
    expect(loaded.backupStatus.recovery_hold).toBe(true);
    expect(loaded.backupStatus.backups[0].id).toBe(
      "bookward-20261120T190000Z-aaaa1111",
    );
    expect("dismissRecoveryHold" in actions).toBe(false);

    fetchMock.mockClear();
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          detail:
            "A recovery hold is active for this profile database. Confirm creating a manual snapshot while keeping the recovery hold active.",
        }),
        {
          status: 409,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    const unconfirmedCreate = await actions.createBackup!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: new FormData(),
      }),
    } as never);
    expect(unconfirmedCreate).toMatchObject({ status: 409 });
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/backups/create",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({}),
      }),
    );

    fetchMock.mockClear();
    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          backup: { created_at: "2026-11-21T20:05:00+00:00" },
          status: {
            ...backupStatus,
            recovery_hold: true,
            recovery_hold_at: "2026-11-21T20:00:00+00:00",
          },
        }),
        {
          status: 200,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    const createBody = new FormData();
    createBody.set("confirmRecoveryHold", "CONFIRM");
    const createdResult = await actions.createBackup!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: createBody,
      }),
    } as never);
    expect(createdResult).toMatchObject({
      delta: {
        backupStatus: {
          recovery_hold: true,
          recovery_hold_at: "2026-11-21T20:00:00+00:00",
        },
      },
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/backups/create",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ confirm_recovery_hold: true }),
      }),
    );
  });

  it("preserves HTTP 400 BackupError guidance from createBackup instead of engine unavailable", async () => {
    const backupGuidance =
      "Could not write to the private Bookward backup directory. Check container write permissions on the mounted backup path.";
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: backupGuidance }), {
        status: 400,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const result = await actions.createBackup!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: new FormData(),
      }),
    } as never);

    expect(result).toMatchObject({
      status: 400,
      data: { message: backupGuidance },
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/backups/create",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({}),
      }),
    );
  });

  it("propagates HTTP 409 when restoring a candidate from a disabled source", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          detail:
            "This book's source is disabled. Re-enable the source in Sources to return it to Discover, or use Shortlist or Mark Read here.",
        }),
        {
          status: 409,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("id", "9");
    body.set("status", "recommended");
    const result = (await actions.decide!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never)) as { status: number; data: { message: string } };

    expect(result.status).toBe(409);
    expect(result.data.message).toContain("source is disabled");
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/recommendations/9/feedback",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ action: "restore" }),
      }),
    );
  });

  it("forwards historical undated Mark Read submissions and validates optional dates", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ status: "read", read_id: 12 }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("id", "42");
    body.set("historical", "true");
    body.set("rating", "4");
    const result = await actions.markRead!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message: "Added past read to your reading history with a 4-star rating.",
      delta: {
        books: [{ id: 42, status: "read" }],
        read: {
          id: 12,
          candidate_id: 42,
          title: "",
          author: "",
          rating: 4,
          read_at: null,
          already_present: false,
        },
      },
    });
    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/recommendations/42/read",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ rating: 4, historical: true }),
      }),
    );

    const futureBody = new FormData();
    futureBody.set("id", "42");
    futureBody.set("read_at", "2099-01-01");
    const futureResult = (await actions.markRead!({
      request: new Request("http://afterword.test", { method: "POST", body: futureBody }),
    } as never)) as { status: number; data: { message: string } };
    expect(futureResult.status).toBe(400);
    expect(futureResult.data.message).toContain("cannot be in the future");
    expect(fetchMock).toHaveBeenCalledTimes(1);

    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ status: "read", read_id: 13, read_at: "2024-06" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    const partialBody = new FormData();
    partialBody.set("id", "42");
    partialBody.set("read_at", "2024/06");
    partialBody.set("timezone", "Asia/Tokyo");
    const partialResult = await actions.markRead!({
      request: new Request("http://afterword.test", { method: "POST", body: partialBody }),
    } as never);
    expect(partialResult).toMatchObject({
      delta: { read: { id: 13, read_at: "2024-06" } },
    });
    expect(fetchMock).toHaveBeenLastCalledWith(
      "http://127.0.0.1:8000/api/recommendations/42/read",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({ read_at: "2024-06", timezone: "Asia/Tokyo" }),
      }),
    );

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          status: "read",
          read_id: 19,
          title: "Good Omens",
          author: "Neil Gaiman",
          rating: 5,
          read_at: "2026-04-01",
          already_present: true,
          transitioned_shortlist_ids: [42, 77, 88, 77],
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    const siblingBody = new FormData();
    siblingBody.set("id", "42");
    siblingBody.set("rating", "5");
    siblingBody.set("read_at", "2026-04-01");
    const siblingResult = await actions.markRead!({
      request: new Request("http://afterword.test", { method: "POST", body: siblingBody }),
    } as never);
    expect(siblingResult).toEqual({
      message: "Marked Read and added to your history with a 5-star rating.",
      delta: {
        books: [
          { id: 42, status: "read" },
          { id: 77, status: "read" },
          { id: 88, status: "read" },
        ],
        read: {
          id: 19,
          candidate_id: 42,
          title: "Good Omens",
          author: "Neil Gaiman",
          rating: 5,
          read_at: "2026-04-01",
          already_present: true,
        },
      },
    });

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          status: "read",
          read_id: 21,
          title: "Good Omens",
          author: "Neil Gaiman",
          rating: 5,
          read_at: "2026-04-02",
          already_present: false,
          positions: [
            { id: 55, shortlist_position: 1 },
            { id: 66, shortlist_position: 2 },
          ],
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    const positionsBody = new FormData();
    positionsBody.set("id", "42");
    positionsBody.set("rating", "5");
    positionsBody.set("read_at", "2026-04-02");
    const positionsResult = await actions.markRead!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: positionsBody,
      }),
    } as never);
    expect(positionsResult).toEqual({
      message: "Marked Read and added to your history with a 5-star rating.",
      delta: {
        books: [{ id: 42, status: "read" }],
        shortlistPositions: [
          { id: 55, shortlist_position: 1 },
          { id: 66, shortlist_position: 2 },
        ],
        read: {
          id: 21,
          candidate_id: 42,
          title: "Good Omens",
          author: "Neil Gaiman",
          rating: 5,
          read_at: "2026-04-02",
          already_present: false,
        },
      },
    });

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          status: "read",
          read_id: 20,
          title: "Good Omens",
          author: "Terry Pratchett",
          additional_authors: "Neil Gaiman",
          isbn: "9780060853983",
          rating: 4.5,
          read_at: "2026-05-02",
          source: "manual",
          created_at: "2026-05-02T12:00:00Z",
          already_present: false,
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    const metadataBody = new FormData();
    metadataBody.set("id", "42");
    metadataBody.set("rating", "4.5");
    metadataBody.set("read_at", "2026-05-02");
    const metadataResult = await actions.markRead!({
      request: new Request("http://afterword.test", { method: "POST", body: metadataBody }),
    } as never);
    expect(metadataResult).toEqual({
      message: "Marked Read and added to your history with a 4.5-star rating.",
      delta: {
        books: [{ id: 42, status: "read" }],
        read: {
          id: 20,
          candidate_id: 42,
          title: "Good Omens",
          author: "Terry Pratchett",
          additional_authors: "Neil Gaiman",
          isbn: "9780060853983",
          rating: 4.5,
          read_at: "2026-05-02",
          source: "manual",
          created_at: "2026-05-02T12:00:00Z",
          already_present: false,
        },
      },
    });

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          status: "read",
          read_id: 22,
          title: "The Memory Police",
          author: "Yoko Ogawa",
          rating: 5,
          read_at: "2026-05-04",
          country: "  Japan  ",
          already_present: false,
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    const countryBody = new FormData();
    countryBody.set("id", "43");
    countryBody.set("rating", "5");
    countryBody.set("read_at", "2026-05-04");
    const countryResult = await actions.markRead!({
      request: new Request("http://afterword.test", { method: "POST", body: countryBody }),
    } as never);
    expect(countryResult).toEqual({
      message: "Marked Read and added to your history with a 5-star rating.",
      delta: {
        books: [{ id: 43, status: "read" }],
        read: {
          id: 22,
          candidate_id: 43,
          title: "The Memory Police",
          author: "Yoko Ogawa",
          rating: 5,
          read_at: "2026-05-04",
          country: "Japan",
          already_present: false,
        },
      },
    });

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          status: "read",
          read_id: 23,
          title: "Untitled Notes",
          author: "Anonymous",
          rating: null,
          read_at: "2026-05-05",
          country: null,
          already_present: false,
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    const nullCountryBody = new FormData();
    nullCountryBody.set("id", "44");
    nullCountryBody.set("read_at", "2026-05-05");
    const nullCountryResult = await actions.markRead!({
      request: new Request("http://afterword.test", { method: "POST", body: nullCountryBody }),
    } as never);
    expect(nullCountryResult).toEqual({
      message: "Marked Read and added to your history.",
      delta: {
        books: [{ id: 44, status: "read" }],
        read: {
          id: 23,
          candidate_id: 44,
          title: "Untitled Notes",
          author: "Anonymous",
          rating: null,
          read_at: "2026-05-05",
          country: null,
          already_present: false,
        },
      },
    });

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          status: "read",
          read_id: 21,
          title: "Piranesi",
          author: "Susanna Clarke",
          rating: 5,
          read_at: "2026-05-03",
          tags: ["  book-club  ", "OWNED", "BOOK-CLUB", "library   hold"],
          already_present: false,
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    const taggedBody = new FormData();
    taggedBody.set("id", "43");
    taggedBody.set("rating", "5");
    taggedBody.set("read_at", "2026-05-03");
    const taggedResult = await actions.markRead!({
      request: new Request("http://afterword.test", { method: "POST", body: taggedBody }),
    } as never);
    expect(taggedResult).toEqual({
      message: "Marked Read and added to your history with a 5-star rating.",
      delta: {
        books: [{ id: 43, status: "read" }],
        read: {
          id: 21,
          candidate_id: 43,
          title: "Piranesi",
          author: "Susanna Clarke",
          rating: 5,
          read_at: "2026-05-03",
          tags: ["book-club", "OWNED", "library hold"],
          already_present: false,
        },
      },
    });
  });
  it("loads active catalog sweep progress, remaining rows, and retry status in Settings", async () => {
    const overview = {
      recommendations: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };
    const quality = {
      statuses: [
        { quality_status: "accepted", count: 80 },
        { quality_status: "quarantine", count: 12 },
      ],
      identifiers: { total: 92, with_isbn13: 70, with_catalog_match: 80 },
      flags: { catalog_unmatched: 12 },
      version: "candidate-quality-v4",
      audit: {
        status: "failed",
        active: false,
        mode: "full",
        last_mode: "full",
        batch_size: 50,
        subbatch_size: 10,
        remaining: 42,
        progress: 0.6,
        started_at: "2026-11-21 20:00:00.000000",
        completed_at: null,
        job_id: "job-audit-1",
        last_error: "Catalog provider timed out",
        can_retry: true,
      },
    };
    const fetchMock = vi.fn().mockImplementation((input: string) => {
      const payload = input.includes("/api/candidates/quality") ? quality : overview;
      return Promise.resolve(
        new Response(JSON.stringify(payload), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = (await load({
      url: new URL("http://afterword.test/?view=settings"),
      locals: { user: null },
    } as never)) as {
      catalogQuality: {
        audit: {
          status: string;
          mode: string;
          remaining: number;
          progress: number;
          last_error: string | null;
          can_retry: boolean;
        };
      };
    };
    expect(result.catalogQuality.audit).toMatchObject({
      status: "failed",
      mode: "full",
      remaining: 42,
      progress: 0.6,
      last_error: "Catalog provider timed out",
      can_retry: true,
    });

    const failingQualityFetch = vi.fn().mockImplementation((input: string) => {
      if (input.includes("/api/candidates/quality")) {
        return Promise.resolve(
          new Response(JSON.stringify({ detail: "quality unavailable" }), {
            status: 503,
            headers: { "content-type": "application/json" },
          }),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify(overview), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    });
    vi.stubGlobal("fetch", failingQualityFetch);

    const fallbackResult = (await load({
      url: new URL("http://afterword.test/?view=settings"),
      locals: { user: null },
    } as never)) as {
      catalogQuality: {
        statuses: unknown[];
        identifiers: { total: number; with_isbn13: number; with_catalog_match: number };
        audit: { status: string; active: boolean; remaining: number; can_retry: boolean };
      };
    };
    expect(fallbackResult.catalogQuality).toMatchObject({
      statuses: [],
      identifiers: { total: 0, with_isbn13: 0, with_catalog_match: 0 },
      audit: {
        status: "idle",
        active: false,
        remaining: 0,
        can_retry: false,
      },
    });
  });

  it("resets stale client polling overrides on catalog audit actions and revalidates load once on completion", async () => {
    vi.useFakeTimers();
    const { createCatalogQualityPoller } = await import("#lib/catalog-quality.js");
    const overview = {
      recommendations: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };
    let overviewCalls = 0;
    let currentQuality = {
      statuses: [{ quality_status: "accepted", count: 50 }],
      identifiers: { total: 100, with_isbn13: 50, with_catalog_match: 50 },
      flags: {},
      version: "candidate-quality-v4",
      audit: {
        status: "running",
        active: true,
        mode: "incremental",
        last_mode: "incremental",
        batch_size: 50,
        subbatch_size: 10,
        remaining: 50,
        progress: 0.5,
        started_at: "2026-11-28 21:00:00.000000",
        completed_at: null,
        job_id: "job-inc-1",
        last_error: null,
        can_retry: false,
      },
    };

    const serverFetch = vi.fn().mockImplementation((input: string) => {
      if (input.includes("/api/overview")) {
        overviewCalls += 1;
        return Promise.resolve(
          new Response(JSON.stringify(overview), {
            status: 200,
            headers: { "content-type": "application/json" },
          }),
        );
      }
      if (input.includes("/api/candidates/audit")) {
        currentQuality = {
          ...currentQuality,
          audit: {
            ...currentQuality.audit,
            mode: "full",
            last_mode: "full",
            remaining: 100,
            progress: 0,
            job_id: "job-full-2",
          },
        };
        return Promise.resolve(
          new Response(
            JSON.stringify({ job_id: "job-full-2", mode: "full", remaining: 100 }),
            { status: 200, headers: { "content-type": "application/json" } },
          ),
        );
      }
      if (input.includes("/api/jobs/")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({ status: "running", error: null, result: null }),
            { status: 200, headers: { "content-type": "application/json" } },
          ),
        );
      }
      if (input.includes("/api/candidates/quality")) {
        return Promise.resolve(
          new Response(JSON.stringify(currentQuality), {
            status: 200,
            headers: { "content-type": "application/json" },
          }),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify({}), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    });
    vi.stubGlobal("fetch", serverFetch);

    let serverData = (await load({
      url: new URL("http://afterword.test/?view=settings"),
      locals: { user: { profile_id: "profile-1" } },
    } as never)) as { catalogQuality: typeof currentQuality };
    expect(overviewCalls).toBe(1);

    let catalogQualityOverride = null as typeof currentQuality | null;
    let pollTick = 0;
    const poller = createCatalogQualityPoller({
      fetchImpl: async () => {
        pollTick += 1;
        const active = pollTick < 3;
        currentQuality = {
          ...currentQuality,
          statuses: [{ quality_status: "accepted", count: 50 + pollTick * 25 }],
          audit: {
            ...currentQuality.audit,
            status: active ? "running" : "complete",
            active,
            remaining: active ? 100 - pollTick * 50 : 0,
            progress: active ? pollTick / 3 : 1,
          },
        };
        return new Response(JSON.stringify(currentQuality), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      },
      getProfileHeaders: () => ({ "x-bookward-profile": "profile-1" }),
      onUpdate: (next) => {
        catalogQualityOverride = next as typeof currentQuality;
      },
      onResetOverride: () => {
        catalogQualityOverride = null;
      },
      onInvalidate: async () => {
        serverData = (await load({
          url: new URL("http://afterword.test/?view=settings"),
          locals: { user: { profile_id: "profile-1" } },
        } as never)) as { catalogQuality: typeof currentQuality };
        poller.reset();
      },
    });

    const cleanup = poller.start();
    await vi.advanceTimersByTimeAsync(4000);
    expect(catalogQualityOverride?.audit.remaining).toBe(50);
    expect(overviewCalls).toBe(1);

    // Submitting auditCatalog returns a delta without reloading /api/overview and resets stale overrides.
    const form = new FormData();
    form.set("mode", "full");
    const actionPending = actions.auditCatalog!({
      request: new Request("http://afterword.test", { method: "POST", body: form }),
    } as never);
    await vi.advanceTimersByTimeAsync(2 * 250);
    const actionResult = await actionPending;
    expect(actionResult).toMatchObject({
      reloadWorkspace: false,
      delta: {
        catalogAuditPatch: expect.objectContaining({
          active: true,
          mode: "full",
          remaining: 100,
          job_id: "job-full-2",
        }),
      },
    });
    poller.reset();
    expect(catalogQualityOverride).toBeNull();
    expect(overviewCalls).toBe(1);

    // Active poll tick 2 does not call /api/overview; tick 3 completes and revalidates load once.
    await vi.advanceTimersByTimeAsync(4000);
    expect(overviewCalls).toBe(1);
    await vi.advanceTimersByTimeAsync(4000);
    expect(overviewCalls).toBe(2);
    expect(serverData.catalogQuality.audit.active).toBe(false);

    // Subsequent intervals after completion make zero additional /api/overview calls.
    await vi.advanceTimersByTimeAsync(12000);
    expect(overviewCalls).toBe(2);
    cleanup();
  });

  it("queues incremental, full, and retried catalog audits through the engine", async () => {
    vi.useFakeTimers();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ job_id: "12345678-audit", mode: "full", remaining: 120 }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ status: "running", error: null, result: null }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ status: "running", error: null, result: null }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ job_id: "87654321-retry", mode: "full", remaining: 70 }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "complete",
            error: null,
            result: JSON.stringify({ remaining: 20 }),
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const fullForm = new FormData();
    fullForm.set("mode", "full");
    const fullPending = actions.auditCatalog!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: fullForm,
      }),
    } as never);
    await vi.advanceTimersByTimeAsync(2 * 250);
    await expect(fullPending).resolves.toEqual({
      message: "Full catalog audit queued in bounded 50-book batches (120 books remaining).",
      job_id: "12345678-audit",
      pending: true,
      reloadWorkspace: false,
      delta: {
        catalogAuditPatch: {
          status: "running",
          active: true,
          mode: "full",
          remaining: 120,
          job_id: "12345678-audit",
          last_error: null,
        },
      },
    });
    expect(fetchMock.mock.calls[0][0]).toBe(
      "http://127.0.0.1:8000/api/candidates/audit",
    );
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      mode: "full",
    });

    const retryPending = actions.retryCatalogAudit!({} as never);
    await vi.advanceTimersByTimeAsync(250);
    await expect(retryPending).resolves.toEqual({
      message:
        "Catalog audit retry batch finished; 20 books remaining in the background.",
      reloadWorkspace: false,
      delta: {
        catalogAuditPatch: {
          status: "queued",
          active: true,
          mode: "full",
          remaining: 20,
          job_id: "87654321-retry",
          last_error: null,
          can_retry: false,
        },
      },
    });
    expect(JSON.parse(String((fetchMock.mock.calls[3][1] as RequestInit).body))).toEqual({
      retry: true,
    });
  });

  it("handles invalid audit mode, failed audit jobs, engine errors, and non-quarantined retry responses", async () => {
    vi.useFakeTimers({ toNotFake: ["setImmediate", "clearImmediate"] });
    const fetchMock = vi
      .fn()
      // 1. auditCatalog failed job with sanitized error
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ job_id: "audit-fail-1", mode: "incremental" }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "failed",
            error: "Catalog provider timed out",
            result: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      // 2. auditCatalog failed job with empty error -> fallback message
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ job_id: "audit-fail-2", mode: "full" }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ status: "failed", error: "", result: null }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      // 3. retryCatalogAudit failed job with empty error -> fallback message
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ job_id: "retry-fail-1", mode: "full" }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ status: "failed", error: null, result: null }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      // 4. auditCatalog engine HTTP error
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ detail: "Catalog audit is already running." }),
          { status: 409, headers: { "content-type": "application/json" } },
        ),
      )
      // 5. retryCatalogAudit engine HTTP error
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ detail: "Catalog audit service unavailable." }),
          { status: 503, headers: { "content-type": "application/json" } },
        ),
      )
      // 6. retryCatalogAudit non-quarantined pending patch sets can_retry: false
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ job_id: "99887766-retry-pending", mode: "incremental", remaining: 14 }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ status: "queued", error: null, result: null }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ status: "queued", error: null, result: null }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const invalidForm = new FormData();
    invalidForm.set("mode", "deep-scan");
    const invalidResult = await actions.auditCatalog!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: invalidForm,
      }),
    } as never);
    expect(invalidResult).toMatchObject({
      status: 400,
      data: { message: "Choose a valid catalog audit mode." },
    });
    expect(fetchMock).not.toHaveBeenCalled();

    const incForm = new FormData();
    incForm.set("mode", "incremental");
    const failedAuditWithDetailPromise = actions.auditCatalog!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: incForm,
      }),
    } as never);
    await vi.advanceTimersByTimeAsync(250);
    expect(await failedAuditWithDetailPromise).toMatchObject({
      status: 502,
      data: { message: "Catalog provider timed out" },
    });

    const fullForm = new FormData();
    fullForm.set("mode", "full");
    const failedAuditFallbackPromise = actions.auditCatalog!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: fullForm,
      }),
    } as never);
    await vi.advanceTimersByTimeAsync(250);
    expect(await failedAuditFallbackPromise).toMatchObject({
      status: 502,
      data: { message: "Full catalog audit failed." },
    });

    const failedRetryFallbackPromise = actions.retryCatalogAudit!({} as never);
    await vi.advanceTimersByTimeAsync(250);
    expect(await failedRetryFallbackPromise).toMatchObject({
      status: 502,
      data: { message: "Catalog audit retry failed." },
    });

    const conflictForm = new FormData();
    conflictForm.set("mode", "incremental");
    const auditEngineError = await actions.auditCatalog!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: conflictForm,
      }),
    } as never);
    expect(auditEngineError).toMatchObject({
      status: 409,
      data: { message: "Catalog audit is already running." },
    });

    const retryEngineError = await actions.retryCatalogAudit!({} as never);
    expect(retryEngineError).toMatchObject({
      status: 503,
      data: { message: "Bookward's recommendation engine is unavailable." },
    });

    const pendingRetryPromise = actions.retryCatalogAudit!({} as never);
    await vi.advanceTimersByTimeAsync(2 * 250);
    await expect(pendingRetryPromise).resolves.toEqual({
      message: "Catalog audit retry queued (99887766).",
      job_id: "99887766-retry-pending",
      pending: true,
      reloadWorkspace: false,
      delta: {
        catalogAuditPatch: {
          status: "queued",
          active: true,
          mode: "incremental",
          remaining: 14,
          job_id: "99887766-retry-pending",
          last_error: null,
          can_retry: false,
        },
      },
    });
  });

  it("exposes LLM reranker status, redacted errors, and attempt timestamps from overview", async () => {
    const overview = {
      recommendations: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
        llm_rerank: {
          enabled: true,
          pairwise_enabled: true,
          provider: "openai",
          api_url: "https://api.openai.com/v1/chat/completions",
          model: "gpt-4o-mini",
          api_key_set: true,
          last_status: "failed",
          last_error: "HTTP 401: Incorrect API key [redacted]",
          last_attempt_at: "2026-11-21T20:00:00+00:00",
          last_success_at: "2026-11-20T12:00:00+00:00",
          cooldown_until: "2026-11-21T20:05:00+00:00",
        },
      },
    };
    const fetchMock = vi.fn().mockImplementation(
      () =>
        new Response(JSON.stringify(overview), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const result = (await load({
      url: new URL("http://afterword.test/?view=settings"),
      locals: { user: null },
    } as never)) as {
      profile: {
        llm_rerank: {
          enabled: boolean;
          last_status: string;
          last_error: string;
          last_attempt_at: string;
          cooldown_until: string;
        };
      };
    };

    expect(result.profile.llm_rerank).toMatchObject({
      enabled: true,
      pairwise_enabled: true,
      last_status: "failed",
      last_error: "HTTP 401: Incorrect API key [redacted]",
      last_attempt_at: "2026-11-21T20:00:00+00:00",
      cooldown_until: "2026-11-21T20:05:00+00:00",
    });
  });

  it("validates, saves, and tests LLM reranker settings through engine actions", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ saved: true, checked: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: "Private, loopback, and link-local addresses are not allowed",
          }),
          {
            status: 400,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: "LLM connection check failed: HTTP 401: Incorrect API key [redacted]",
          }),
          {
            status: 502,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ ok: true, model: "gpt-4o-mini" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: "LLM connection test failed: HTTP 401: Incorrect API key [redacted]",
          }),
          {
            status: 502,
            headers: { "content-type": "application/json" },
          },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const missingUrl = new FormData();
    missingUrl.set("enabled", "on");
    missingUrl.set("model", "gpt-4o-mini");
    const missingResult = (await actions.configureLlmRerank!({
      request: new Request("http://afterword.test", { method: "POST", body: missingUrl }),
    } as never)) as { status: number; data: { error: boolean; message: string } };
    expect(missingResult.status).toBe(400);
    expect(missingResult.data.error).toBe(true);
    expect(fetchMock).not.toHaveBeenCalled();

    const validBody = new FormData();
    validBody.set("enabled", "on");
    validBody.set("provider", "openai");
    validBody.set("apiUrl", "https://api.openai.com/v1/chat/completions");
    validBody.set("model", "gpt-4o-mini");
    validBody.set("apiKey", "sk-live");
    await expect(
      actions.configureLlmRerank!({
        request: new Request("http://afterword.test", { method: "POST", body: validBody }),
      } as never),
    ).resolves.toEqual({
      message: "LLM reranker settings saved and verified.",
      delta: {
        profile: {
          llm_rerank: {
            enabled: true,
            pairwise_enabled: false,
            mode: "",
            provider: "openai",
            api_url: "https://api.openai.com/v1/chat/completions",
            model: "gpt-4o-mini",
            api_key_set: true,
            last_status: "succeeded",
            last_error: "",
            last_attempt_at: "",
            last_success_at: "",
            cooldown_until: "",
          },
        },
      },
    });

    const loopbackBody = new FormData();
    loopbackBody.set("enabled", "on");
    loopbackBody.set("apiUrl", "http://127.0.0.1:11434/v1");
    loopbackBody.set("model", "llama3.2");
    const blockedResult = (await actions.configureLlmRerank!({
      request: new Request("http://afterword.test", { method: "POST", body: loopbackBody }),
    } as never)) as { status: number; data: { error: boolean; message: string } };
    expect(blockedResult.status).toBe(400);
    expect(blockedResult.data.message).toContain("Private, loopback");

    const failedSaveProbe = (await actions.configureLlmRerank!({
      request: new Request("http://afterword.test", { method: "POST", body: validBody }),
    } as never)) as { status: number; data: { error: boolean; message: string } };
    expect(failedSaveProbe.status).toBe(502);
    expect(failedSaveProbe.data.message).toContain("LLM connection check failed:");
    expect(failedSaveProbe.data.message).toContain("[redacted]");

    const testBody = new FormData();
    testBody.set("provider", "openai");
    testBody.set("apiUrl", "https://api.openai.com/v1/chat/completions");
    testBody.set("model", "gpt-4o-mini");
    await expect(
      actions.testLlmRerank!({
        request: new Request("http://afterword.test", { method: "POST", body: testBody }),
      } as never),
    ).resolves.toEqual({
      message: "LLM connection verified (gpt-4o-mini).",
    });

    const failedProbeResult = (await actions.testLlmRerank!({
      request: new Request("http://afterword.test", { method: "POST", body: testBody }),
    } as never)) as { status: number; data: { error: boolean; message: string } };
    expect(failedProbeResult.status).toBe(502);
    expect(failedProbeResult.data.message).toContain("[redacted]");
  });

  it("clears stale provider URLs, rolls back failed edits, and computes degraded badge status", async () => {
    const {
      applyLlmRerankFormOverrides,
      llmCardStatus,
      resetLlmRerankOverrides,
      selectLlmCatalogProvider,
    } = await import("#lib/llm-rerank-ui.js");

    const catalog = [
      {
        id: "openai",
        name: "OpenAI",
        api: "https://api.openai.com/v1/chat/completions",
        models: [{ id: "gpt-4o-mini", name: "GPT-4o mini" }],
      },
      {
        id: "bedrock",
        name: "Amazon Bedrock",
        api: "",
        models: [{ id: "claude-sonnet", name: "Claude Sonnet" }],
      },
    ];

    const firstPick = selectLlmCatalogProvider("openai", catalog);
    expect(firstPick.apiUrl).toBe("https://api.openai.com/v1/chat/completions");

    // Switching to a provider without a preset catalog URL clears the stale OpenAI URL.
    const secondPick = selectLlmCatalogProvider("bedrock", catalog);
    expect(secondPick.apiUrl).toBe("");
    expect(secondPick.model).toBe("claude-sonnet");

    // Optimistic draft edits revert cleanly to null overrides on rollback so persisted settings win.
    const draftForm = new FormData();
    draftForm.set("enabled", "on");
    draftForm.set("provider", "custom");
    draftForm.set("apiUrl", "http://127.0.0.1:8080/v1");
    draftForm.set("model", "local-model");
    expect(applyLlmRerankFormOverrides(draftForm)).toEqual({
      enabled: true,
      provider: "custom",
      apiUrl: "http://127.0.0.1:8080/v1",
      model: "local-model",
    });
    expect(resetLlmRerankOverrides()).toEqual({
      enabled: null,
      provider: null,
      apiUrl: null,
      model: null,
    });

    expect(llmCardStatus({ enabled: false, last_status: "failed", last_error: "boom" })).toMatchObject({
      state: "disabled",
      label: "Disabled",
      degraded: false,
    });
    expect(llmCardStatus({ enabled: true, last_status: "succeeded", last_error: "" })).toMatchObject({
      state: "enabled",
      label: "Enabled",
      badgeClass: "preset-tonal-success",
      degraded: false,
    });
    expect(llmCardStatus({ enabled: true, last_status: "failed", last_error: "HTTP 401" })).toMatchObject({
      state: "degraded",
      label: "Degraded",
      badgeClass: "preset-tonal-warning",
      degraded: true,
    });
  });

  it("surfaces skipped reasons and delivered book counts from manual digest runs", async () => {
    vi.useFakeTimers();
    try {
      const outcomes = [
        {
          payload: { status: "skipped", reason: "no_new_recommendations", items: 0 },
          expected:
            "Digest skipped: no new recommendations matched your minimum score. Your weekly schedule stays armed.",
        },
        {
          payload: { status: "skipped", reason: "already_delivered", period: "2026-W47", items: 4 },
          expected: "Digest skipped: 2026-W47 was already delivered.",
        },
        {
          payload: { status: "skipped", reason: "no_channels", items: 4 },
          expected: "Digest skipped: enable and save at least one delivery channel first.",
        },
        {
          payload: { status: "sent", period: "2026-W47", items: 3 },
          expected: "Digest sent with 3 books.",
        },
      ];

      for (const { payload, expected } of outcomes) {
        const fetchMock = vi
          .fn()
          .mockResolvedValueOnce(
            new Response(JSON.stringify({ job_id: "job-digest-1" }), {
              status: 200,
              headers: { "content-type": "application/json" },
            }),
          )
          .mockResolvedValueOnce(
            new Response(
              JSON.stringify({
                status: "complete",
                error: null,
                result: JSON.stringify(payload),
              }),
              { status: 200, headers: { "content-type": "application/json" } },
            ),
          );
        vi.stubGlobal("fetch", fetchMock);
        const promise = actions.runDigest!({} as never);
        await vi.advanceTimersByTimeAsync(500);
        await expect(promise).resolves.toEqual({ message: expected });
      }
    } finally {
      vi.useRealTimers();
    }
  });

  it("surfaces top-level retry_delivery error strings on failed digest retries", async () => {
    vi.useFakeTimers();
    try {
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(
          new Response(JSON.stringify({ job_id: "job-retry-1" }), {
            status: 200,
            headers: { "content-type": "application/json" },
          }),
        )
        .mockResolvedValueOnce(
          new Response(
            JSON.stringify({
              status: "complete",
              error: null,
              result: JSON.stringify({
                id: "550e8400-e29b-41d4-a716-446655440000",
                status: "failed",
                error: "Discord webhook returned HTTP 404",
              }),
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          ),
        );
      vi.stubGlobal("fetch", fetchMock);
      const body = new FormData();
      body.set("id", "550e8400-e29b-41d4-a716-446655440000");
      const promise = actions.retryDigest!({
        request: new Request("http://afterword.test", { method: "POST", body }),
      } as never);
      await vi.advanceTimersByTimeAsync(500);
      const result = (await promise) as { status: number; data: { message: string; error: boolean } };
      expect(result.status).toBe(502);
      expect(result.data.message).toBe("Discord webhook returned HTTP 404");
    } finally {
      vi.useRealTimers();
    }
  });

  it("imports CSV and TSV exports across all seven trackers and names each provider accurately", async () => {
    const cases = [
      {
        source: "goodreads_csv",
        imported: 1,
        filename: "goodreads.csv",
        type: "text/csv",
        expected: "Imported 1 book from Goodreads.",
      },
      {
        source: "storygraph_csv",
        imported: 3,
        filename: "storygraph.csv",
        type: "text/csv",
        expected: "Imported 3 books from The StoryGraph.",
      },
      {
        source: "bookwyrm_csv",
        imported: 2,
        filename: "bookwyrm.csv",
        type: "text/csv",
        expected: "Imported 2 books from BookWyrm.",
      },
      {
        source: "calibre_csv",
        imported: 4,
        filename: "calibre.csv",
        type: "text/csv",
        expected: "Imported 4 books from Calibre.",
      },
      {
        source: "openlibrary_csv",
        imported: 2,
        filename: "openlibrary.csv",
        type: "text/csv",
        expected: "Imported 2 books from Open Library.",
      },
      {
        source: "openreads_csv",
        imported: 5,
        filename: "openreads.csv",
        type: "text/csv",
        expected: "Imported 5 books from OpenReads.",
      },
      {
        source: "librarything_tsv",
        imported: 1,
        filename: "librarything.tsv",
        type: "text/tab-separated-values",
        expected: "Imported 1 book from LibraryThing.",
      },
      {
        source: "hardcover_csv",
        imported: 3,
        filename: "hardcover.csv",
        type: "text/csv",
        expected: "Imported 3 books from Hardcover.",
      },
      {
        source: "fable_csv",
        imported: 2,
        filename: "fable.csv",
        type: "text/csv",
        expected: "Imported 2 books from Fable.",
      },
      {
        source: "libby_timeline",
        imported: 3,
        filename: "libbytimeline-activities.json",
        type: "application/json",
        expected: "Imported 3 books from Libby.",
      },
    ];

    for (const item of cases) {
      const fetchMock = vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            imported: item.imported,
            source: item.source,
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      );
      vi.stubGlobal("fetch", fetchMock);
      const body = new FormData();
      body.set(
        "file",
        new File(["Title\tAuthors\nPiranesi\tSusanna Clarke\n"], item.filename, {
          type: item.type,
        }),
      );
      const result = await actions.importCsv!({
        request: new Request("http://afterword.test", { method: "POST", body }),
      } as never);
      expect(result).toEqual({
        message: item.expected,
        reloadWorkspace: true,
      });
      expect(fetchMock.mock.calls[0][0]).toBe(
        "http://127.0.0.1:8000/api/import/csv",
      );
    }
  });

  it("proxies Libby Timeline JSON preview with active loans and active holds counts", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          source: "libby_timeline",
          total_rows: 5,
          ready_to_import: 1,
          shelves: { "to-read": 1, "currently-reading": 1, "did-not-finish": 0 },
          shelf_items: 2,
          active_loans: 1,
          active_holds: 1,
          duplicates_merged: 2,
          skipped: 0,
          invalid_ratings: 0,
          importable_invalid_ratings: 0,
          unique_tags: 0,
          tagged_books: 0,
          items: [
            {
              title: "The Left Hand of Darkness",
              author: "Ursula K. Le Guin",
              rating: null,
              read_at: "2026-01-28",
            },
          ],
          skip_reasons: [],
          invalid_rating_rows: [],
          duplicate_rows: [],
        }),
        {
          status: 200,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set(
      "file",
      new File([JSON.stringify({ version: 1, timeline: [] })], "libbytimeline-activities.json", {
        type: "application/json",
      }),
    );
    const result = await actions.previewCsv!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toMatchObject({
      message:
        "Detected Libby · 1 book ready · 2 shelf items · 1 active loan · 1 active hold.",
      csvPreview: {
        source: "libby_timeline",
        provider: "Libby",
        readyToImport: 1,
        shelfItems: 2,
        activeLoans: 1,
        activeHolds: 1,
        duplicatesMerged: 2,
      },
    });
  });

  it("omits 0 books ready in Libby Timeline previews for active-loan and return-only exports", async () => {
    const returnedReason =
      "Returned loan: Libby doesn't record whether it was finished";
    const cases = [
      {
        payload: {
          source: "libby_timeline",
          total_rows: 4,
          ready_to_import: 0,
          shelves: { "to-read": 1, "currently-reading": 2, "did-not-finish": 0 },
          shelf_items: 3,
          active_loans: 2,
          active_holds: 1,
          duplicates_merged: 0,
          skipped: 1,
          invalid_ratings: 0,
          importable_invalid_ratings: 0,
          unique_tags: 0,
          tagged_books: 0,
          items: [],
          skip_reasons: [
            {
              row_number: 4,
              title: "Piranesi",
              reason: returnedReason,
            },
          ],
          invalid_rating_rows: [],
          duplicate_rows: [],
        },
        expectedMessage:
          "Detected Libby · 3 shelf items · 2 active loans · 1 active hold.",
      },
      {
        payload: {
          source: "libby_timeline",
          total_rows: 2,
          ready_to_import: 0,
          shelves: { "to-read": 0, "currently-reading": 0, "did-not-finish": 0 },
          shelf_items: 0,
          active_loans: 0,
          active_holds: 0,
          duplicates_merged: 0,
          skipped: 2,
          invalid_ratings: 0,
          importable_invalid_ratings: 0,
          unique_tags: 0,
          tagged_books: 0,
          items: [],
          skip_reasons: [
            {
              row_number: 1,
              title: "Piranesi",
              reason: returnedReason,
            },
            {
              row_number: 2,
              title: "The Dispossessed",
              reason: returnedReason,
            },
          ],
          invalid_rating_rows: [],
          duplicate_rows: [],
        },
        expectedMessage: "Detected Libby.",
      },
    ];

    for (const item of cases) {
      const fetchMock = vi.fn().mockResolvedValue(
        new Response(JSON.stringify(item.payload), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
      vi.stubGlobal("fetch", fetchMock);
      const body = new FormData();
      body.set(
        "file",
        new File([JSON.stringify({ version: 1, timeline: [] })], "libbytimeline-activities.json", {
          type: "application/json",
        }),
      );
      const result = await actions.previewCsv!({
        request: new Request("http://afterword.test", { method: "POST", body }),
      } as never);
      expect(result).toMatchObject({
        message: item.expectedMessage,
        csvPreview: {
          source: "libby_timeline",
          provider: "Libby",
          readyToImport: 0,
        },
      });
    }
  });

  it("formats Libby Timeline import summaries for active loans, return-only, and unsupported activities", async () => {
    const returnedReason =
      "Returned loan: Libby doesn't record whether it was finished";
    const cases = [
      {
        payload: {
          imported: 0,
          source: "libby_timeline",
          total_rows: 4,
          shelves: { "to-read": 1, "currently-reading": 2, "did-not-finish": 0 },
          shelf_items: 3,
          active_loans: 2,
          active_holds: 1,
          duplicates_merged: 0,
          skipped: 1,
          invalid_ratings: 0,
          skip_reasons: [
            {
              row_number: 4,
              title: "Piranesi",
              reason: returnedReason,
            },
          ],
          invalid_rating_rows: [],
          duplicate_rows: [],
        },
        expectedMessage: "Synced 2 active loans and 1 active hold from Libby.",
        expectedSkipReason: returnedReason,
      },
      {
        payload: {
          imported: 0,
          source: "libby_timeline",
          total_rows: 1,
          shelves: { "to-read": 0, "currently-reading": 0, "did-not-finish": 0 },
          shelf_items: 0,
          active_loans: 0,
          active_holds: 0,
          duplicates_merged: 0,
          skipped: 1,
          invalid_ratings: 0,
          skip_reasons: [
            {
              row_number: 1,
              title: "Piranesi",
              reason: returnedReason,
            },
          ],
          invalid_rating_rows: [],
          duplicate_rows: [],
        },
        expectedMessage: "Synced Libby timeline.",
        expectedSkipReason: returnedReason,
      },
      {
        payload: {
          imported: 0,
          source: "libby_timeline",
          total_rows: 1,
          shelves: { "to-read": 0, "currently-reading": 0, "did-not-finish": 0 },
          shelf_items: 0,
          active_loans: 0,
          active_holds: 0,
          duplicates_merged: 0,
          skipped: 1,
          invalid_ratings: 0,
          skip_reasons: [
            {
              row_number: 1,
              title: "Sampled Book",
              reason: "Unsupported activity type: Sampled",
            },
          ],
          invalid_rating_rows: [],
          duplicate_rows: [],
        },
        expectedMessage: "Synced Libby timeline.",
        expectedSkipReason: "Unsupported activity type: Sampled",
      },
    ];

    for (const item of cases) {
      const fetchMock = vi.fn().mockResolvedValue(
        new Response(JSON.stringify(item.payload), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
      vi.stubGlobal("fetch", fetchMock);
      const body = new FormData();
      body.set(
        "file",
        new File([JSON.stringify({ version: 1, timeline: [] })], "libbytimeline-activities.json", {
          type: "application/json",
        }),
      );
      const result = await actions.importCsv!({
        request: new Request("http://afterword.test", { method: "POST", body }),
      } as never);
      expect(result).toMatchObject({
        message: item.expectedMessage,
        reloadWorkspace: true,
        csvImport: {
          source: "libby_timeline",
          imported: 0,
          skipped: 1,
          skipReasons: [
            expect.objectContaining({ reason: item.expectedSkipReason }),
          ],
        },
      });
    }
  });

  async function advanceCsvJobTimers<T>(pending: T | Promise<T>, ms: number): Promise<T> {
    const promise = Promise.resolve(pending);
    let settled = false;
    promise.then(
      () => {
        settled = true;
      },
      () => {
        settled = true;
      },
    );
    while (!settled && vi.getTimerCount() === 0) {
      await new Promise<void>((resolve) => setImmediate(resolve));
    }
    if (!settled) await vi.advanceTimersByTimeAsync(ms);
    return promise;
  }

  it("reports CSV import completion and recommendation refresh status", async () => {
    vi.useFakeTimers({ toNotFake: ["setImmediate", "clearImmediate"] });
    try {
      const body = new FormData();
      body.set(
        "file",
        new File(["Title,Authors\nPiranesi,Susanna Clarke\n"], "storygraph.csv", {
          type: "text/csv",
        }),
      );
      const request = () =>
        actions.importCsv!({
          request: new Request("http://afterword.test", { method: "POST", body }),
        } as never);
      const response = (value: unknown) =>
        new Response(JSON.stringify(value), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(
          response({ imported: 3, source: "storygraph_csv", job_id: "job-sg-complete" }),
        )
        .mockResolvedValueOnce(
          response({ status: "complete", error: null, result: '{"scored":3}' }),
        );
      vi.stubGlobal("fetch", fetchMock);

      const completePromise = request();
      await advanceCsvJobTimers(completePromise, 500);
      await expect(completePromise).resolves.toEqual({
        message: "Imported 3 books from The StoryGraph and refreshed recommendations.",
        reloadWorkspace: true,
      });
      expect(fetchMock).toHaveBeenCalledTimes(2);

      fetchMock.mockReset();
      fetchMock
        .mockResolvedValueOnce(
          response({ imported: 1, source: "goodreads_csv", job_id: "job-gr-failed" }),
        )
        .mockResolvedValueOnce(
          response({ status: "failed", error: "Scoring failed.", result: null }),
        );
      const failedPromise = request();
      await advanceCsvJobTimers(failedPromise, 500);
      await expect(failedPromise).resolves.toMatchObject({
        status: 502,
        data: { message: "Scoring failed.", error: true },
      });
      expect(fetchMock).toHaveBeenCalledTimes(2);

      const runningJobId = "550e8400-e29b-41d4-a716-446655440099";
      fetchMock.mockReset();
      fetchMock.mockImplementation((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/api/import/csv")) {
          return Promise.resolve(
            response({ imported: 3, source: "storygraph_csv", job_id: runningJobId }),
          );
        }
        return Promise.resolve(
          response({ status: "running", error: null, result: null }),
        );
      });
      const runningPromise = request();
      await expect(
        advanceCsvJobTimers(runningPromise, 20 * 500),
      ).resolves.toEqual({
        message:
          "Imported 3 books from The StoryGraph. Recommendation refresh is still running (550e8400).",
        reloadWorkspace: true,
        job_id: runningJobId,
        pending: true,
      });
      expect(fetchMock).toHaveBeenCalledTimes(21);
    } finally {
      vi.useRealTimers();
    }
  });

  it("retains importGoodreadsCsv compatibility and surfaces 400 format errors clearly", async () => {
    const unsupportedDetail =
      "CSV or TSV must match Goodreads, The StoryGraph, BookWyrm, Calibre, Open Library, OpenReads, or LibraryThing export format";
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ imported: 1, source: "goodreads_csv", job_id: null }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: unsupportedDetail,
          }),
          {
            status: 400,
            headers: { "content-type": "application/json" },
          },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const validBody = new FormData();
    validBody.set(
      "file",
      new File(["Title,Author,My Rating\nDune,Frank Herbert,5\n"], "goodreads.csv", {
        type: "text/csv",
      }),
    );
    await expect(
      actions.importGoodreadsCsv!({
        request: new Request("http://afterword.test", { method: "POST", body: validBody }),
      } as never),
    ).resolves.toEqual({
      message: "Imported 1 book from Goodreads.",
      reloadWorkspace: true,
    });

    const invalidBody = new FormData();
    invalidBody.set(
      "file",
      new File(["Heading,Amount\nSomething,10\n"], "budget.csv", {
        type: "text/csv",
      }),
    );
    const failed = (await actions.importCsv!({
      request: new Request("http://afterword.test", { method: "POST", body: invalidBody }),
    } as never)) as { status: number; data: { message: string } };
    expect(failed.status).toBe(400);
    expect(failed.data.message).toBe(unsupportedDetail);

    const emptyResult = (await actions.importCsv!({
      request: new Request("http://afterword.test", { method: "POST", body: new FormData() }),
    } as never)) as { status: number; data: { message: string } };
    expect(emptyResult.status).toBe(400);
    expect(emptyResult.data.message).toBe(
      "Choose a CSV or TSV library export.",
    );
  });

  it("rejects raw EPUB and OPF files before forwarding a library upload", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    for (const action of [actions.previewCsv!, actions.importCsv!]) {
      for (const [name, type] of [
        ["Book.EPUB", "application/octet-stream"],
        ["metadata.opf", "text/xml"],
        ["book.zip", "application/epub+zip"],
        ["metadata.xml", "application/oebps-package+xml"],
      ]) {
        const body = new FormData();
        body.set("file", new File(["book"], name, { type }));
        const request = new Request("http://afterword.test", { method: "POST", body });
        await expect(action({ request } as never)).resolves.toMatchObject({ status: 400 });
      }
    }
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("validates CSV size, catches 413 body errors, and preserves engine error statuses", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const emptyForm = new FormData();
    await expect(
      actions.importGoodreadsCsv!({
        request: new Request("http://afterword.test", { method: "POST", body: emptyForm }),
      } as never),
    ).resolves.toMatchObject({
      status: 400,
      data: { message: "Choose a CSV or TSV library export.", error: true },
    });

    const oversizedForm = new FormData();
    oversizedForm.set(
      "file",
      new File([new Uint8Array(10_000_001)], "goodreads.csv", { type: "text/csv" }),
    );
    await expect(
      actions.importGoodreadsCsv!({
        request: new Request("http://afterword.test", { method: "POST", body: oversizedForm }),
      } as never),
    ).resolves.toMatchObject({
      status: 413,
      data: { message: expect.stringContaining("10 MB"), error: true },
    });

    const oversizedStoryGraphForm = new FormData();
    oversizedStoryGraphForm.set(
      "file",
      new File([new Uint8Array(10_000_001)], "storygraph.csv", { type: "text/csv" }),
    );
    await expect(
      actions.importCsv!({
        request: new Request("http://afterword.test", {
          method: "POST",
          body: oversizedStoryGraphForm,
        }),
      } as never),
    ).resolves.toMatchObject({
      status: 413,
      data: { message: expect.stringContaining("10 MB"), error: true },
    });

    const streamErrorRequest = new Request("http://afterword.test", {
      method: "POST",
      // @ts-expect-error Node fetch requires half-duplex for streaming request bodies
      duplex: "half",
      headers: {
        "x-bookward-profile": "alice-profile",
        "content-type": "multipart/form-data; boundary=----bookward",
      },
      body: new ReadableStream({
        start(controller) {
          controller.error(Object.assign(new Error("Payload Too Large"), { status: 413 }));
        },
      }),
    });
    await expect(
      actions.importGoodreadsCsv!({ request: streamErrorRequest } as never),
    ).resolves.toMatchObject({
      status: 413,
      data: { message: expect.stringContaining("10 MB"), error: true },
    });
    expect(fetchMock).not.toHaveBeenCalled();

    fetchMock.mockResolvedValueOnce(
      new Response(
        JSON.stringify({ detail: "CSV must match Goodreads or The StoryGraph export format" }),
        {
          status: 400,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    const invalidCsvForm = new FormData();
    invalidCsvForm.set("file", new File(["bad,csv\n"], "bad.csv", { type: "text/csv" }));
    await expect(
      actions.importGoodreadsCsv!({
        request: new Request("http://afterword.test", { method: "POST", body: invalidCsvForm }),
      } as never),
    ).resolves.toMatchObject({
      status: 400,
      data: {
        message: "CSV must match Goodreads or The StoryGraph export format",
        error: true,
      },
    });

    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: "CSV is larger than 10 MB" }), {
        status: 413,
        headers: { "content-type": "application/json" },
      }),
    );
    const engine413Form = new FormData();
    engine413Form.set("file", new File(["Title,Author\nDune,Herbert\n"], "goodreads.csv", { type: "text/csv" }));
    await expect(
      actions.importGoodreadsCsv!({
        request: new Request("http://afterword.test", { method: "POST", body: engine413Form }),
      } as never),
    ).resolves.toMatchObject({
      status: 413,
      data: { message: "CSV is larger than 10 MB", error: true },
    });

    fetchMock.mockResolvedValueOnce(
      new Response(JSON.stringify({ imported: 3, source: "goodreads_csv" }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    const validForm = new FormData();
    validForm.set("file", new File(["Title,Author\nDune,Frank Herbert\n"], "goodreads.csv", { type: "text/csv" }));
    await expect(
      actions.importGoodreadsCsv!({
        request: new Request("http://afterword.test", { method: "POST", body: validForm }),
      } as never),
    ).resolves.toEqual({
      message: "Imported 3 books from Goodreads.",
      reloadWorkspace: true,
    });
  });

  it("gives importCsv a 120-second budget for 20,000-book uploads, propagates request.signal aborts, and surfaces queue-full 503 messages", async () => {
    vi.useFakeTimers({ toNotFake: ["setImmediate", "clearImmediate"] });
    const timeoutSpy = vi.spyOn(AbortSignal, "timeout");
    try {
      let upstreamAborted = false;
      const fetchMock = vi
        .fn()
        .mockImplementationOnce(
          (_url: string, init?: RequestInit) =>
            new Promise<Response>((resolve, reject) => {
              init?.signal?.addEventListener(
                "abort",
                () => reject(init.signal?.reason),
                { once: true },
              );
              setTimeout(() => {
                resolve(
                  new Response(
                    JSON.stringify({
                      imported: 16_000,
                      source: "goodreads_csv",
                      shelves: { "to-read": 3_500, "currently-reading": 500 },
                      shelf_items: 4_000,
                      job_id: null,
                    }),
                    {
                      status: 200,
                      headers: { "content-type": "application/json" },
                    },
                  ),
                );
              }, 45_000);
            }),
        )
        .mockImplementationOnce(
          (_url: string, init?: RequestInit) =>
            new Promise<Response>((_resolve, reject) => {
              init?.signal?.addEventListener(
                "abort",
                () => {
                  upstreamAborted = true;
                  reject(init.signal?.reason ?? new DOMException("Aborted", "AbortError"));
                },
                { once: true },
              );
            }),
        )
        .mockResolvedValueOnce(
          new Response(
            JSON.stringify({
              detail: "Import worker queue is full; try again shortly.",
            }),
            {
              status: 503,
              headers: {
                "content-type": "application/json",
                "cache-control": "private, no-store",
                "retry-after": "1",
              },
            },
          ),
        );
      vi.stubGlobal("fetch", fetchMock);

      const make20kForm = () => {
        const form = new FormData();
        form.set(
          "file",
          new File(["Title,Author,My Rating\nBook 1,Author 1,5\n"], "goodreads-20k.csv", {
            type: "text/csv",
          }),
        );
        return form;
      };

      const longImportPromise = actions.importCsv!({
        request: new Request("http://afterword.test", {
          method: "POST",
          body: make20kForm(),
        }),
      } as never);
      await expect(
        advanceCsvJobTimers(longImportPromise, 45_000),
      ).resolves.toEqual({
        message:
          "Imported 16000 books and synced 4000 shelf books (3500 to-read, 500 currently-reading) from Goodreads.",
        reloadWorkspace: true,
      });
      expect(timeoutSpy).toHaveBeenCalledWith(120_000);

      const clientController = new AbortController();
      const abortedRequest = new Request("http://afterword.test", {
        method: "POST",
        body: make20kForm(),
        signal: clientController.signal,
      });
      const abortedImportPromise = actions.importCsv!({
        request: abortedRequest,
      } as never);
      while (fetchMock.mock.calls.length < 2) {
        await new Promise<void>((resolve) => setImmediate(resolve));
      }
      clientController.abort(new DOMException("Client closed tab", "AbortError"));
      const abortedResult = (await abortedImportPromise) as {
        status: number;
        data: { message: string };
      };
      expect(upstreamAborted).toBe(true);
      expect(abortedResult.status).toBe(503);

      const queueFullResult = await actions.importCsv!({
        request: new Request("http://afterword.test", {
          method: "POST",
          body: make20kForm(),
        }),
      } as never);
      expect(queueFullResult).toMatchObject({
        status: 503,
        data: {
          message: "Import worker queue is full; try again shortly.",
          error: true,
        },
      });
    } finally {
      timeoutSpy.mockRestore();
      vi.useRealTimers();
    }
  });

  it("forwards missing initial Librarr API key validation from the engine without pre-fetching overview", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({ detail: "Enter a Librarr API key for the first connection." }),
        {
          status: 400,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("url", "http://librarr:5050");
    body.set("apiKey", "");
    body.set("mediaType", "audiobook");
    const result = (await actions.configureLibrar!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never)) as { status: number; data: { message: string; error: true } };
    expect(result.status).toBe(400);
    expect(result.data).toEqual({
      message: "Enter a Librarr API key for the first connection.",
      error: true,
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe("http://127.0.0.1:8000/api/settings");
  });

  it("saves embedding settings in a single partial PUT request without pre-fetching overview", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({ saved: true, embedding: { ok: true, checked: true } }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("backend", "ollama");
    body.set("model", "qwen3-embedding:0.6b");
    body.set("url", "http://ollama:11434");
    body.set("apiKey", fixtureEmbeddingApiKey);
    const result = await actions.configureEmbeddings!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toEqual({
      message: "Book matching settings saved and checked.",
      delta: {
        profile: {
          embedding_backend: "ollama",
          embedding_model: "qwen3-embedding:0.6b",
          embedding_url: "http://ollama:11434",
          embedding_api_key_set: true,
        },
      },
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe("http://127.0.0.1:8000/api/settings");
    expect(fetchMock.mock.calls[0][0]).not.toContain("/api/overview");
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      embedding_backend: "ollama",
      embedding_model: "qwen3-embedding:0.6b",
      embedding_url: "http://ollama:11434",
      embedding_api_key: fixtureEmbeddingApiKey,
    });
  });

  it("clears submitted remote url to empty string when configureEmbeddings posts local or fastembed", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            saved: true,
            embedding: { ok: true, checked: true, model: "hashing-768" },
            settings: {
              embedding_backend: "local",
              embedding_model: "hashing-768",
              embedding_url: "",
            },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            saved: true,
            embedding: { ok: true, checked: true, model: "BAAI/bge-small-en-v1.5" },
            settings: {
              embedding_backend: "fastembed",
              embedding_model: "BAAI/bge-small-en-v1.5",
              embedding_url: "",
            },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const localBody = new FormData();
    localBody.set("backend", "local");
    localBody.set("model", "hashing-768");
    localBody.set("url", "  http://127.0.0.1:11434  ");
    localBody.set("apiKey", "");
    const localResult = await actions.configureEmbeddings!({
      request: new Request("http://afterword.test", { method: "POST", body: localBody }),
    } as never);

    expect(localResult).toEqual({
      message: "Book matching settings saved and checked.",
      delta: {
        profile: {
          embedding_backend: "local",
          embedding_model: "hashing-768",
          embedding_url: "",
        },
      },
    });
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      embedding_backend: "local",
      embedding_model: "hashing-768",
      embedding_url: "",
      embedding_api_key: "",
    });

    const fastembedBody = new FormData();
    fastembedBody.set("backend", "fastembed");
    fastembedBody.set("model", "BAAI/bge-small-en-v1.5");
    fastembedBody.set("url", "http://broken-host.invalid:11434");
    fastembedBody.set("apiKey", "");
    const fastembedResult = await actions.configureEmbeddings!({
      request: new Request("http://afterword.test", { method: "POST", body: fastembedBody }),
    } as never);

    expect(fastembedResult).toEqual({
      message: "Book matching settings saved and checked.",
      delta: {
        profile: {
          embedding_backend: "fastembed",
          embedding_model: "BAAI/bge-small-en-v1.5",
          embedding_url: "",
        },
      },
    });
    expect(JSON.parse(String((fetchMock.mock.calls[1][1] as RequestInit).body))).toEqual({
      embedding_backend: "fastembed",
      embedding_model: "BAAI/bge-small-en-v1.5",
      embedding_url: "",
      embedding_api_key: "",
    });
  });

  it("reports a queued embedding rebuild when configureEmbeddings changes the active target", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          saved: true,
          embedding: { ok: true, checked: true },
          rebuild_job_id: "job-rebuild-123",
        }),
        {
          status: 200,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("backend", "fastembed");
    body.set("model", "BAAI/bge-small-en-v1.5");
    body.set("url", "");
    body.set("apiKey", "");
    const result = await actions.configureEmbeddings!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toEqual({
      message: "Book matching settings saved and checked. Embedding rebuild queued.",
      job_id: "job-rebuild-123",
      delta: {
        profile: {
          embedding_backend: "fastembed",
          embedding_model: "BAAI/bge-small-en-v1.5",
          embedding_url: "",
        },
      },
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("propagates cleared embedding status fields in configureEmbeddings delta", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          saved: true,
          embedding: { ok: true, checked: true },
          rebuild_job_id: "job-rebuild-789",
          settings: {
            embedding_backend: "local",
            embedding_model: "hashing-768",
            embedding_url: "",
            embedding_api_key_set: false,
            embedding_last_status: "",
            embedding_last_attempt_at: "",
            embedding_last_success_at: "",
            embedding_last_error: "",
            embedding_failure_count: 0,
            embedding_next_retry_at: "",
            embedding_last_failed_job_kind: "",
          },
        }),
        {
          status: 200,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("backend", "local");
    body.set("model", "hashing-768");
    body.set("url", "");
    body.set("apiKey", "");
    const result = await actions.configureEmbeddings!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toEqual({
      message: "Book matching settings saved and checked. Embedding rebuild queued.",
      job_id: "job-rebuild-789",
      delta: {
        profile: {
          embedding_backend: "local",
          embedding_model: "hashing-768",
          embedding_url: "",
          embedding_api_key_set: false,
          embedding_last_status: "",
          embedding_last_attempt_at: "",
          embedding_last_success_at: "",
          embedding_last_error: "",
          embedding_failure_count: 0,
          embedding_next_retry_at: "",
          embedding_last_failed_job_kind: "",
        },
      },
    });
  });

  it("also reports a queued embedding rebuild when configureEmbeddings receives job_id", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          saved: true,
          embedding: { ok: true, checked: true },
          job_id: "job-rebuild-405",
        }),
        {
          status: 200,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const body = new FormData();
    body.set("backend", "fastembed");
    body.set("model", "BAAI/bge-small-en-v1.5");
    body.set("url", "");
    body.set("apiKey", "");
    const result = await actions.configureEmbeddings!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toEqual({
      message: "Book matching settings saved and checked. Embedding rebuild queued.",
      job_id: "job-rebuild-405",
      delta: {
        profile: {
          embedding_backend: "fastembed",
          embedding_model: "BAAI/bge-small-en-v1.5",
          embedding_url: "",
        },
      },
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("gives configureEmbeddings a 120-second proxy budget for 45-second cold warmups and surfaces 400 host rejections", async () => {
    vi.useFakeTimers();
    const timeoutSpy = vi.spyOn(AbortSignal, "timeout");
    try {
      const fetchMock = vi
        .fn()
        .mockImplementationOnce(
          (_url: string, init?: RequestInit) =>
            new Promise<Response>((resolve, reject) => {
              init?.signal?.addEventListener("abort", () => reject(init.signal?.reason), {
                once: true,
              });
              setTimeout(() => {
                resolve(
                  new Response(
                    JSON.stringify({ saved: true, embedding: { ok: true, checked: true } }),
                    {
                      status: 200,
                      headers: { "content-type": "application/json" },
                    },
                  ),
                );
              }, 45_000);
            }),
        )
        .mockResolvedValueOnce(
          new Response(
            JSON.stringify({
              detail: "Private, loopback, and link-local addresses are not allowed",
            }),
            {
              status: 400,
              headers: { "content-type": "application/json" },
            },
          ),
        );
      vi.stubGlobal("fetch", fetchMock);

      const coldBody = new FormData();
      coldBody.set("backend", "fastembed");
      coldBody.set("model", "BAAI/bge-small-en-v1.5");
      coldBody.set("url", "http://ollama:11434");
      coldBody.set("apiKey", "");

      const pendingWarmup = actions.configureEmbeddings!({
        request: new Request("http://afterword.test", { method: "POST", body: coldBody }),
      } as never);
      await vi.advanceTimersByTimeAsync(45_000);
      const warmupResult = await pendingWarmup;

      expect(warmupResult).toEqual({
        message: "Book matching settings saved and checked.",
        delta: {
          profile: {
            embedding_backend: "fastembed",
            embedding_model: "BAAI/bge-small-en-v1.5",
            embedding_url: "",
          },
        },
      });
      expect(timeoutSpy).toHaveBeenCalledWith(120_000);

      const blockedBody = new FormData();
      blockedBody.set("backend", "ollama");
      blockedBody.set("model", "qwen3-embedding:0.6b");
      blockedBody.set("url", "http://127.0.0.1:11434");
      blockedBody.set("apiKey", "");

      const rejected = (await actions.configureEmbeddings!({
        request: new Request("http://afterword.test", { method: "POST", body: blockedBody }),
      } as never)) as { status: number; data: { message: string; error: true } };

      expect(rejected.status).toBe(400);
      expect(rejected.data).toEqual({
        message: "Private, loopback, and link-local addresses are not allowed",
        error: true,
      });
    } finally {
      timeoutSpy.mockRestore();
      vi.useRealTimers();
    }
  });

  it("toggles the default source in one engine request and forwards 404 when absent", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 1, enabled: 0, job_id: null }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Default source not found." }), {
          status: 404,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const toggled = await actions.toggleDefault!({
      request: new Request("http://afterword.test", { method: "POST" }),
    } as never);
    expect(toggled).toEqual({
      message: "Upcoming-book source updated.",
      reloadWorkspace: false,
      delta: {
        profile: { default_source_enabled: 0 },
        sourceToggle: {
          id: 1,
          enabled: 0,
          isDefault: true,
          demotedCandidates: 0,
          affectedRecommended: 0,
          purgedDemo: 0,
        },
      },
    });

    const missing = (await actions.toggleDefault!({
      request: new Request("http://afterword.test", { method: "POST" }),
    } as never)) as { status: number; data: { message: string; error: true } };
    expect(missing.status).toBe(404);
    expect(missing.data).toEqual({
      message: "Default source not found.",
      error: true,
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0][0]).toBe(
      "http://127.0.0.1:8000/api/sources/default/toggle",
    );
    expect(fetchMock.mock.calls[1][0]).toBe(
      "http://127.0.0.1:8000/api/sources/default/toggle",
    );
  });

  it("scopes SSR recommendation_run_id strictly to recommended books and keeps empty run IDs when no eligible exposures exist", async () => {
    const baseOverview = {
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };
    let activeOverview: Record<string, unknown> = {
      ...baseOverview,
      recommendation_run_id: "run-ssr-mixed",
      recommendations_has_more: true,
      recommendations: [
        {
          id: 1,
          title: "Recommended A",
          author: "Writer A",
          description: "",
          cover_url: "",
          source_url: "",
          release_date: null,
          date_kind: "unknown",
          genres: [],
          score: 92,
          explanation: [],
          status: "recommended",
          source_name: "Feed",
        },
        {
          id: 2,
          title: "Saved B",
          author: "Writer B",
          description: "",
          cover_url: "",
          source_url: "",
          release_date: null,
          date_kind: "unknown",
          genres: [],
          score: 88,
          explanation: [],
          status: "saved",
          source_name: "Feed",
        },
        {
          id: 3,
          title: "Imported C",
          author: "Writer C",
          description: "",
          cover_url: "",
          source_url: "",
          release_date: null,
          date_kind: "unknown",
          genres: [],
          score: 85,
          explanation: [],
          status: "imported",
          source_name: "Feed",
        },
      ],
      decisions: [],
    };
    const fetchMock = vi.fn().mockImplementation(
      () =>
        new Response(JSON.stringify(activeOverview), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const mixedLoad = (await load({
      url: new URL("http://afterword.test/"),
      locals: { user: null },
    } as never)) as {
      recommendation_run_id: string;
      recommendations_has_more: boolean;
      books: Array<{ id: number; status: string; recommendation_run_id: string }>;
    };
    expect(mixedLoad.recommendation_run_id).toBe("run-ssr-mixed");
    expect(mixedLoad.recommendations_has_more).toBe(true);
    expect(
      mixedLoad.books.map((book) => ({
        id: book.id,
        status: book.status,
        recommendation_run_id: book.recommendation_run_id,
      })),
    ).toEqual([
      { id: 1, status: "recommended", recommendation_run_id: "run-ssr-mixed" },
      { id: 2, status: "saved", recommendation_run_id: "" },
      { id: 3, status: "imported", recommendation_run_id: "" },
    ]);

    activeOverview = {
      ...baseOverview,
      recommendation_run_id: "run-stale-bogus",
      recommendations_has_more: false,
      recommendations: [
        {
          id: 2,
          title: "Saved B",
          author: "Writer B",
          description: "",
          cover_url: "",
          source_url: "",
          release_date: null,
          date_kind: "unknown",
          genres: [],
          score: 88,
          explanation: [],
          status: "saved",
          recommendation_run_id: "run-stale-bogus",
          source_name: "Feed",
        },
      ],
      decisions: [],
    };
    const savedOnlyLoad = (await load({
      url: new URL("http://afterword.test/?view=saved"),
      locals: { user: null },
    } as never)) as {
      recommendation_run_id: string;
      recommendations_has_more: boolean;
      books: Array<{ id: number; status: string; recommendation_run_id: string }>;
    };
    expect(savedOnlyLoad.recommendation_run_id).toBe("");
    expect(savedOnlyLoad.recommendations_has_more).toBe(false);
    expect(savedOnlyLoad.books[0]?.recommendation_run_id).toBe("run-stale-bogus");

    activeOverview = {
      ...baseOverview,
      recommendation_run_id: "run-ssr-exact-24",
      recommendations_has_more: false,
      recommendations: Array.from({ length: 24 }, (_, index) => ({
        id: 100 + index,
        title: `Exact Final ${index + 1}`,
        author: `Author ${index + 1}`,
        description: "",
        cover_url: "",
        source_url: "",
        release_date: null,
        date_kind: "unknown",
        genres: ["Science Fiction"],
        score: 95 - index * 0.2,
        explanation: [],
        status: "recommended",
        recommendation_run_id: "run-ssr-exact-24",
        source_name: "Feed",
      })),
      decisions: [],
    };
    const exactFullSsrLoad = (await load({
      url: new URL("http://afterword.test/"),
      locals: { user: null },
    } as never)) as {
      recommendation_run_id: string;
      recommendations_has_more: boolean;
      books: Array<{ id: number; status: string; recommendation_run_id: string }>;
    };
    expect(exactFullSsrLoad.recommendation_run_id).toBe("run-ssr-exact-24");
    expect(exactFullSsrLoad.recommendations_has_more).toBe(false);
    expect(exactFullSsrLoad.books).toHaveLength(24);
    expect(
      exactFullSsrLoad.books.every(
        (book) => book.recommendation_run_id === "run-ssr-exact-24",
      ),
    ).toBe(true);
  });

  it("disconnects Librarr by clearing URL and setting clear_librarr_api_key", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ saved: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Engine unavailable" }), {
          status: 503,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const disconnected = await actions.disconnectLibrar!({} as never);
    expect(disconnected).toEqual({
      message: "Librarr disconnected.",
      delta: {
        profile: {
          librarr_url: "",
          librar_url: "",
          librarr_api_key_set: false,
          librar_connected: 0,
        },
      },
    });
    expect(fetchMock.mock.calls[0][0]).toBe("http://127.0.0.1:8000/api/settings");
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      librarr_url: "",
      librarr_api_key: "",
      clear_librarr_api_key: true,
    });

    const failed = (await actions.disconnectLibrar!({} as never)) as {
      status: number;
      data: { message: string; error: true };
    };
    expect(failed.status).toBe(503);
    expect(failed.data).toEqual({
      message: "Bookward's recommendation engine is unavailable.",
      error: true,
    });
  });

  it("forwards clear_embedding_api_key when clearApiKey is checked in configureEmbeddings", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({ saved: true, embedding: { ok: true, checked: true } }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const body = new FormData();
    body.set("backend", "openai-compatible");
    body.set("model", "bge-m3");
    body.set("url", "http://vllm:8000/v1");
    body.set("apiKey", ignoredFixtureApiKey);
    body.set("clearApiKey", "on");

    const result = await actions.configureEmbeddings!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(result).toEqual({
      message: "Book matching settings saved and checked.",
      delta: {
        profile: {
          embedding_backend: "openai-compatible",
          embedding_model: "bge-m3",
          embedding_url: "http://vllm:8000/v1",
          embedding_api_key_set: false,
        },
      },
    });
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      embedding_backend: "openai-compatible",
      embedding_model: "bge-m3",
      embedding_url: "http://vllm:8000/v1",
      embedding_api_key: "",
      clear_embedding_api_key: true,
    });
  });

  it("renders degraded recovery mode on / and /?view=settings when fenced while keeping HTTP 503 for real engine outages", async () => {
    const fenceDetail =
      "Profile database is unavailable because an interrupted restore has not been recovered. Restore a valid backup or ask an administrator to clear the restore journal.";
    const snapshots = [
      {
        id: "bookward-20261128T120000Z-a1b2c3d4",
        created_at: "2026-11-28T12:00:00Z",
        size_bytes: 65536,
      },
    ];
    const fencedFetch = vi.fn().mockImplementation((input: string) => {
      if (input.includes("/api/overview")) {
        return Promise.resolve(
          new Response(JSON.stringify({ detail: fenceDetail }), {
            status: 503,
            headers: { "content-type": "application/json" },
          }),
        );
      }
      if (input.includes("/api/backups")) {
        return Promise.resolve(
          new Response(
            JSON.stringify({
              enabled: true,
              interval_hours: 24,
              retention_count: 14,
              last_success_at: "2026-11-28T12:00:00Z",
              last_error: "That backup is no longer available.",
              next_backup_at: null,
              backups: snapshots,
            }),
            {
              status: 200,
              headers: { "content-type": "application/json" },
            },
          ),
        );
      }
      return Promise.resolve(
        new Response(JSON.stringify({ detail: fenceDetail }), {
          status: 503,
          headers: { "content-type": "application/json" },
        }),
      );
    });
    vi.stubGlobal("fetch", fencedFetch);

    for (const targetUrl of [
      "http://afterword.test/",
      "http://afterword.test/?view=settings",
    ]) {
      const recoveredLoad = (await load({
        url: new URL(targetUrl),
        locals: {
          user: {
            id: "u-1",
            profile_id: "profile-1",
            username: "reader",
            display_name: "Reader",
            role: "user",
          },
        },
      } as never)) as {
        restoreFenced: boolean;
        restoreFenceDetail: string;
        books: unknown[];
        backupStatus: { backups: typeof snapshots; last_error: string | null };
      };
      expect(recoveredLoad.restoreFenced).toBe(true);
      expect(recoveredLoad.restoreFenceDetail).toBe(fenceDetail);
      expect(recoveredLoad.books).toEqual([]);
      expect(recoveredLoad.backupStatus.backups).toEqual(snapshots);
      expect(recoveredLoad.backupStatus.last_error).toBe(
        "That backup is no longer available.",
      );
    }

    // Real engine outages must still throw HTTP 503 instead of entering recovery mode.
    const outageFetch = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: "Upstream gateway timeout" }), {
        status: 503,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", outageFetch);
    let thrown: unknown = null;
    try {
      await load({
        url: new URL("http://afterword.test/"),
        locals: { user: null },
      } as never);
    } catch (err) {
      thrown = err;
    }
    expect(isHttpError(thrown, 503)).toBe(true);
  });

  it("reports recovery completion when restoreBackup clears an unrecovered restore journal", async () => {
    const backupId = "bookward-20261128T120000Z-a1b2c3d4";
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            restored: true,
            restored_backup: backupId,
            safety_backup: { id: backupId },
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            restored: true,
            restored_backup: backupId,
            safety_backup: { id: "bookward-20261128T120500Z-99887766" },
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const makeRestoreForm = () => {
      const form = new FormData();
      form.set("backupId", backupId);
      form.set("confirm", "RESTORE");
      return form;
    };

    const fencedResult = await actions.restoreBackup!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: makeRestoreForm(),
      }),
    } as never);
    expect(fencedResult).toEqual({
      message: "Database restored from snapshot and recovery mode cleared.",
      reloadWorkspace: true,
    });

    const healthyResult = await actions.restoreBackup!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: makeRestoreForm(),
      }),
    } as never);
    expect(healthyResult).toEqual({
      message:
        "Database restored. A safety backup of the previous database was created first.",
      reloadWorkspace: true,
    });
  });

  it("accepts untagged include_genres previews and supports zero-match confirmation on source creation", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ count: 4, raw_count: 4, untagged_count: 4 }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 22, job_id: "job-22" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ count: 0, raw_count: 8, untagged_count: 0 }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ count: 0, raw_count: 8, untagged_count: 0 }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 23, job_id: "job-23" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const untaggedForm = new FormData();
    untaggedForm.set("label", "Publisher List");
    untaggedForm.set("url", "https://publisher.example/upcoming");
    untaggedForm.set("includeGenres", "Science Fiction");
    const untaggedAdded = await actions.source!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: untaggedForm,
      }),
    } as never);
    expect(untaggedAdded).toEqual({
      message:
        "Permanent source added; its first scan is queued (4 books matched, 4 untagged queued for catalog verification).",
      job_id: "job-22",
      source_id: 22,
      delta: {
        sourceUpsert: {
          id: 22,
          name: "Publisher List",
          label: "Publisher List",
          url: "https://publisher.example/upcoming",
          enabled: 1,
          kind: "web",
          is_default: 0,
          is_custom: true,
          lifecycle: "permanent",
          filters: { include_genres: ["Science Fiction"], exclude_genres: [] },
          last_status: null,
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });

    const zeroMatchForm = new FormData();
    zeroMatchForm.set("label", "Tagged Feed");
    zeroMatchForm.set("url", "https://tagged.example/feed.xml");
    zeroMatchForm.set("lifecycle", "one_time");
    zeroMatchForm.set("includeGenres", "Cyberpunk");
    const unconfirmed = (await actions.source!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: zeroMatchForm,
      }),
    } as never)) as {
      status: number;
      data: {
        message: string;
        sourceZeroMatchConfirm?: {
          label: string;
          url: string;
          lifecycle: string;
          includeGenres: string;
          rawCount: number;
        };
      };
    };
    expect(unconfirmed.status).toBe(400);
    expect(unconfirmed.data.message).toContain("0 of 8 books");
    expect(unconfirmed.data.sourceZeroMatchConfirm).toMatchObject({
      label: "Tagged Feed",
      url: "https://tagged.example/feed.xml",
      lifecycle: "one_time",
      includeGenres: "Cyberpunk",
      rawCount: 8,
    });

    const confirmedForm = new FormData();
    confirmedForm.set("label", "Tagged Feed");
    confirmedForm.set("url", "https://tagged.example/feed.xml");
    confirmedForm.set("lifecycle", "one_time");
    confirmedForm.set("includeGenres", "Cyberpunk");
    confirmedForm.set("confirmZeroMatch", "1");
    const confirmed = await actions.source!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: confirmedForm,
      }),
    } as never);
    expect(confirmed).toEqual({
      message:
        "Zero-match one-time import confirmed and added; its first scan is queued (0 of 8 books matched).",
      job_id: "job-23",
      source_id: 23,
      delta: {
        sourceUpsert: {
          id: 23,
          name: "Tagged Feed",
          label: "Tagged Feed",
          url: "https://tagged.example/feed.xml",
          enabled: 1,
          kind: "web",
          is_default: 0,
          is_custom: true,
          lifecycle: "one_time",
          filters: { include_genres: ["Cyberpunk"], exclude_genres: [] },
          last_status: null,
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });
  });

  it("accepts untagged include_genres previews and supports zero-match confirmation when editing a custom source URL", async () => {
    const existingSources = [
      {
        id: 14,
        name: "Custom Shelf",
        url: "https://books.example/old.xml",
        enabled: 1,
        kind: "web",
        is_default: 0,
        is_custom: true,
        lifecycle: "permanent",
        filters: { include_genres: ["Science Fiction"], exclude_genres: [] },
        last_status: "ok:3",
        last_scanned_at: "2026-04-01T00:00:00Z",
      },
    ];
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify(existingSources), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ count: 5, raw_count: 5, untagged_count: 5 }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 14,
            name: "Custom Shelf",
            url: "https://books.example/untagged-list",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify(existingSources), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ count: 0, raw_count: 9, untagged_count: 0 }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify(existingSources), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ count: 0, raw_count: 9, untagged_count: 0 }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 14,
            name: "Custom Shelf",
            url: "https://books.example/tagged-romance.xml",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const untaggedEdit = new FormData();
    untaggedEdit.set("id", "14");
    untaggedEdit.set("label", "Custom Shelf");
    untaggedEdit.set("url", "https://books.example/untagged-list");
    const untaggedSaved = await actions.editSource!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: untaggedEdit,
      }),
    } as never);
    expect(untaggedSaved).toEqual({
      message:
        "Source updated; a fresh scan is queued (5 books matched, 5 untagged queued for catalog verification). Earlier books stay attributed to this source.",
      delta: {
        sourceUpsert: {
          id: 14,
          name: "Custom Shelf",
          label: "Custom Shelf",
          url: "https://books.example/untagged-list",
          enabled: 1,
          kind: "web",
          is_default: 0,
          is_custom: true,
          lifecycle: "permanent",
          filters: { include_genres: ["Science Fiction"], exclude_genres: [] },
          last_status: "ok:3",
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });

    const zeroMatchEdit = new FormData();
    zeroMatchEdit.set("id", "14");
    zeroMatchEdit.set("label", "Custom Shelf");
    zeroMatchEdit.set("url", "https://books.example/tagged-romance.xml");
    const warning = (await actions.editSource!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: zeroMatchEdit,
      }),
    } as never)) as {
      status: number;
      data: {
        message: string;
        editSource?: { id: number; label: string; url: string };
        editZeroMatchConfirm?: { id: number; rawCount: number };
      };
    };
    expect(warning.status).toBe(400);
    expect(warning.data.message).toContain("0 of 9 books");
    expect(warning.data.editZeroMatchConfirm).toEqual({ id: 14, rawCount: 9 });

    const confirmedEdit = new FormData();
    confirmedEdit.set("id", "14");
    confirmedEdit.set("label", "Custom Shelf");
    confirmedEdit.set("url", "https://books.example/tagged-romance.xml");
    confirmedEdit.set("confirmZeroMatch", "1");
    const confirmedSaved = await actions.editSource!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: confirmedEdit,
      }),
    } as never);
    expect(confirmedSaved).toEqual({
      message:
        "Zero-match source update confirmed and saved; a fresh scan is queued (0 of 9 books matched). Earlier books stay attributed to this source.",
      delta: {
        sourceUpsert: {
          id: 14,
          name: "Custom Shelf",
          label: "Custom Shelf",
          url: "https://books.example/tagged-romance.xml",
          enabled: 1,
          kind: "web",
          is_default: 0,
          is_custom: true,
          lifecycle: "permanent",
          filters: { include_genres: ["Science Fiction"], exclude_genres: [] },
          last_status: "ok:3",
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });
  });

  it("validates OPML file presence and 2 MB size cap before calling the engine", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    for (const badFile of [null, "", new File([], "empty.opml")]) {
      const body = new FormData();
      if (badFile !== null) body.set("file", badFile);
      const result = await actions.importOpml!({
        request: new Request("http://afterword.test", { method: "POST", body }),
      } as never);
      expect(result).toMatchObject({
        status: 400,
        data: { message: "Choose an OPML or XML subscription file.", error: true },
      });
    }

    const oversized = new FormData();
    oversized.set(
      "file",
      new File([new Uint8Array(2_000_001)], "huge.opml", {
        type: "text/x-opml",
      }),
    );
    const tooLarge = await actions.importOpml!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: oversized,
      }),
    } as never);
    expect(tooLarge).toMatchObject({
      status: 413,
      data: {
        message:
          "OPML files must be 2 MB or smaller (up to 250 feeds). Choose a smaller OPML file and try again.",
        error: true,
      },
    });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("forwards OPML uploads with lifecycle and normalized genre filters and formats batch summaries", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 2,
            duplicates: 1,
            skipped: 1,
            skip_reasons: [
              {
                url: "http://insecure.example/feed.xml",
                reason: "Only public HTTPS feed URLs are allowed.",
              },
            ],
            job_id: "job-opml-1",
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 0,
            duplicates: 2,
            skipped: 0,
            skip_reasons: [],
            job_id: null,
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const xml = '<opml version="2.0"><body><outline xmlUrl="https://books.example/feed.xml"/></body></opml>';
    const body = new FormData();
    body.set("file", new File([xml], "feeds.opml", { type: "application/xml" }));
    body.set("lifecycle", "one_time");
    body.set("includeGenres", " Science Fiction, fantasy, science fiction ");
    body.set("excludeGenres", " romance ");

    const imported = await actions.importOpml!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(imported).toEqual({
      message:
        "Added 2 one-time imports (1 duplicate, 1 skipped); background scan queued.",
      job_id: "job-opml-1",
      reloadWorkspace: true,
      opmlImport: {
        imported: 2,
        duplicates: 1,
        skipped: 1,
        skipReasons: [
          {
            url: "http://insecure.example/feed.xml",
            reason: "Only public HTTPS feed URLs are allowed.",
          },
        ],
      },
    });

    const [target, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(target).toBe("http://127.0.0.1:8000/api/sources/opml");
    expect(init.method).toBe("POST");
    const forwardedForm = init.body as FormData;
    expect(forwardedForm.get("lifecycle")).toBe("one_time");
    expect(JSON.parse(String(forwardedForm.get("filters")))).toEqual({
      include_genres: ["Science Fiction", "fantasy"],
      exclude_genres: ["romance"],
    });
    const uploadedFile = forwardedForm.get("file") as File;
    expect(uploadedFile.name).toBe("feeds.opml");

    const reupload = await actions.importOpml!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);
    expect(reupload).toEqual({
      message: "No new sources added (2 duplicates).",
      opmlImport: {
        imported: 0,
        duplicates: 2,
        skipped: 0,
        skipReasons: [],
      },
    });
  });

  it("fetches /api/sources instead of /api/overview when configureSourceFilters omits url", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify([
            {
              id: 3,
              name: "Science Fiction Association",
              url: "https://sfwa.example/awards",
              enabled: 1,
              kind: "association",
              is_default: 0,
              lifecycle: "permanent",
              filters: { include_genres: [], exclude_genres: [] },
              last_status: "ok:18",
              last_scanned_at: "2026-10-01T00:00:00Z",
            },
          ]),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 3,
            job_id: "job-filter-3",
            source: {
              id: 3,
              name: "Science Fiction Association",
              url: "https://sfwa.example/awards",
              enabled: 1,
              kind: "association",
              is_default: 0,
              lifecycle: "permanent",
              filters: { include_genres: ["Sci-Fi"], exclude_genres: ["Horror"] },
              last_status: "ok:18",
              last_scanned_at: null,
              last_attempted_at: null,
            },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const body = new FormData();
    body.set("id", "3");
    body.set("includeGenres", "Sci-Fi");
    body.set("excludeGenres", "Horror");
    const result = await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", { method: "POST", body }),
    } as never);

    expect(result).toEqual({
      message: "Source filters updated; a fresh scan is queued.",
      job_id: "job-filter-3",
      delta: {
        sourceUpsert: {
          id: 3,
          name: "Science Fiction Association",
          label: "Science Fiction Association",
          url: "https://sfwa.example/awards",
          enabled: 1,
          kind: "association",
          is_default: 0,
          is_custom: false,
          lifecycle: "permanent",
          filters: { include_genres: ["Sci-Fi"], exclude_genres: ["Horror"] },
          last_status: "ok:18",
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls[0][0]).toBe("http://127.0.0.1:8000/api/sources");
    expect(fetchMock.mock.calls[1][0]).toBe("http://127.0.0.1:8000/api/sources/3");
    for (const [calledUrl] of fetchMock.mock.calls) {
      expect(String(calledUrl)).not.toContain("/api/overview");
    }
  });

  it("signals reloadWorkspace only when disabling a candidate-owning source or completing an audit", async () => {
    vi.useFakeTimers();
    try {
      const fetchMock = vi
        .fn()
        .mockResolvedValueOnce(
          new Response(
            JSON.stringify({
              id: 9,
              enabled: 0,
              demoted_candidates: 4,
              affected_recommended: 6,
              purged_demo: 0,
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          ),
        )
        .mockResolvedValueOnce(
          new Response(
            JSON.stringify({
              id: 9,
              enabled: 1,
              demoted_candidates: 0,
              affected_recommended: 6,
              purged_demo: 0,
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          ),
        )
        .mockResolvedValueOnce(
          new Response(
            JSON.stringify({ job_id: "audit-done", mode: "incremental", remaining: 5 }),
            { status: 200, headers: { "content-type": "application/json" } },
          ),
        )
        .mockResolvedValueOnce(
          new Response(
            JSON.stringify({
              status: "complete",
              error: null,
              result: JSON.stringify({
                remaining: 0,
                quality_summary: {
                  statuses: [{ quality_status: "accepted", count: 50 }],
                  identifiers: { total: 50, with_isbn13: 45, with_catalog_match: 48 },
                  flags: {},
                  version: "v4",
                  audit: { status: "complete", active: false, mode: "incremental", remaining: 0, progress: 1 },
                },
              }),
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          ),
        );
      vi.stubGlobal("fetch", fetchMock);

      const toggleForm = new FormData();
      toggleForm.set("id", "9");
      const disabledOwning = await actions.toggleSource!({
        request: new Request("http://afterword.test", { method: "POST", body: toggleForm }),
      } as never);
      expect(disabledOwning).toMatchObject({
        message: "Source preference updated.",
        reloadWorkspace: true,
        delta: {
          sourcePatch: { id: 9, enabled: 0 },
          sourceToggle: {
            id: 9,
            enabled: 0,
            isDefault: false,
            demotedCandidates: 4,
            affectedRecommended: 6,
            purgedDemo: 0,
          },
        },
      });

      const reenabled = await actions.toggleSource!({
        request: new Request("http://afterword.test", { method: "POST", body: toggleForm }),
      } as never);
      expect(reenabled).toMatchObject({
        message: "Source preference updated.",
        reloadWorkspace: false,
        delta: {
          sourcePatch: { id: 9, enabled: 1 },
        },
      });

      const auditForm = new FormData();
      auditForm.set("mode", "incremental");
      const auditPromise = actions.auditCatalog!({
        request: new Request("http://afterword.test", { method: "POST", body: auditForm }),
      } as never);
      await vi.advanceTimersByTimeAsync(250);
      const completedAudit = await auditPromise;
      expect(completedAudit).toMatchObject({
        message: "Incremental catalog audit complete and recommendations queued for refresh.",
        reloadWorkspace: true,
        delta: {
          catalogQuality: {
            audit: { status: "complete", active: false, remaining: 0, progress: 1 },
          },
        },
      });
    } finally {
      vi.useRealTimers();
    }
  });

  it("includes non-secret API token metadata in createApiToken and excludes revoked rows from revokeApiToken deltas", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 11,
            name: "Kobo Sync",
            token_prefix: "bkw_live_abc",
            scope: "read",
            expires_at: "2027-02-26T10:00:00+00:00",
            created_at: "2026-11-28T10:00:00Z",
            last_used_at: null,
            revoked_at: null,
            token: fixtureCreatedToken,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            revoked: true,
            id: 11,
            tokens: [
              {
                id: 11,
                name: "Kobo Sync",
                token_prefix: "bkw_live_abc",
                scope: "read",
                expires_at: "2027-02-26T10:00:00+00:00",
                created_at: "2026-11-28T10:00:00Z",
                last_used_at: null,
                revoked_at: "2026-11-28T10:05:00Z",
              },
              {
                id: 12,
                name: "Legacy Automation",
                token_prefix: "bkw_live_def",
                created_at: "2026-10-01T08:00:00Z",
                last_used_at: "2026-11-01T09:15:00Z",
                revoked_at: null,
              },
            ],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const createBody = new FormData();
    createBody.set("name", "Kobo Sync");
    const created = (await actions.createApiToken!({
      request: new Request("http://afterword.test", { method: "POST", body: createBody }),
    } as never)) as {
      token: string;
      delta: { apiTokenAdded: Record<string, unknown> };
    };
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({
      name: "Kobo Sync",
      scope: "read",
      expiration: "90d",
    });
    expect(created.token).toBe(fixtureCreatedToken);
    expect(created.delta.apiTokenAdded).toEqual({
      id: 11,
      name: "Kobo Sync",
      token_prefix: "bkw_live_abc",
      scope: "read",
      expires_at: "2027-02-26T10:00:00+00:00",
      created_at: "2026-11-28T10:00:00Z",
      last_used_at: null,
      revoked_at: null,
    });
    expect(JSON.stringify(created.delta)).not.toContain(fixtureCreatedToken);

    const revokeBody = new FormData();
    revokeBody.set("id", "11");
    const revoked = await actions.revokeApiToken!({
      request: new Request("http://afterword.test", { method: "POST", body: revokeBody }),
    } as never);
    expect(revoked).toEqual({
      message: "API token revoked.",
      delta: {
        apiTokenRevokedId: 11,
        profile: {
          api_tokens: [
            {
              id: 12,
              name: "Legacy Automation",
              token_prefix: "bkw_live_def",
              scope: "read_write",
              expires_at: null,
              created_at: "2026-10-01T08:00:00Z",
              last_used_at: "2026-11-01T09:15:00Z",
              revoked_at: null,
            },
          ],
        },
      },
    });
  });

  it("validates API token scope and custom expiration bounds before calling the engine", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      new Response(
        JSON.stringify({
          id: 19,
          name: "Custom Writer",
          token_prefix: "bkw_live_xyz",
          scope: "read_write",
          expires_at: "2027-01-15T23:59:59+00:00",
          created_at: "2026-12-06T12:00:00Z",
          last_used_at: null,
          revoked_at: null,
          token: fixtureCreatedToken,
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const invalidScopeBody = new FormData();
    invalidScopeBody.set("name", "Bad Scope");
    invalidScopeBody.set("scope", "admin");
    await expect(
      actions.createApiToken!({
        request: new Request("http://afterword.test", {
          method: "POST",
          body: invalidScopeBody,
        }),
      } as never),
    ).resolves.toMatchObject({ status: 400 });

    const invalidCustomBody = new FormData();
    invalidCustomBody.set("name", "Too Far");
    invalidCustomBody.set("scope", "read");
    invalidCustomBody.set("expiration", "custom");
    invalidCustomBody.set("expires_at", "2099-01-01");
    await expect(
      actions.createApiToken!({
        request: new Request("http://afterword.test", {
          method: "POST",
          body: invalidCustomBody,
        }),
      } as never),
    ).resolves.toMatchObject({ status: 400 });
    expect(fetchMock).not.toHaveBeenCalled();

    const validCustomDate = new Date(Date.now() + 14 * 86_400_000)
      .toISOString()
      .slice(0, 10);
    const validBody = new FormData();
    validBody.set("name", "Custom Writer");
    validBody.set("scope", "read_write");
    validBody.set("expiration", "custom");
    validBody.set("expires_at", validCustomDate);
    const created = (await actions.createApiToken!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: validBody,
      }),
    } as never)) as { delta: { apiTokenAdded: Record<string, unknown> } };
    expect(JSON.parse(String(fetchMock.mock.calls[0]?.[1]?.body))).toEqual({
      name: "Custom Writer",
      scope: "read_write",
      expiration: "custom",
      expires_at: validCustomDate,
    });
    expect(created.delta.apiTokenAdded).toMatchObject({
      id: 19,
      scope: "read_write",
      expires_at: "2027-01-15T23:59:59+00:00",
    });
  });

  it("returns queued job IDs across all 14 background actions and omits scan suffix when switching a disabled source to one-time", async () => {
    const u = (n: number) => `550e8400-e29b-41d4-a716-4466554400${String(n).padStart(2, "0")}`;

    // Disabled source switched to one_time -> job_id is null, no scan queued suffix
    const disabledOneTimeFetch = vi.fn().mockResolvedValueOnce(
      new Response(JSON.stringify({ id: 9, job_id: null }), {
        status: 200,
        headers: { "content-type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", disabledOneTimeFetch);
    const disabledOneTimeForm = new FormData();
    disabledOneTimeForm.set("id", "9");
    await expect(
      actions.switchSourceToOneTime!({
        request: new Request("http://afterword.test", { method: "POST", body: disabledOneTimeForm }),
      } as never),
    ).resolves.toEqual({
      message: "Source changed to a one-time import.",
      delta: {
        sourcePatch: {
          id: 9,
          lifecycle: "one_time",
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });

    // Enabled source switched via switchSourceToOneTime & switchSourceToPermanent
    const lifecycleFetch = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 9, job_id: u(1) }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 9, job_id: u(2) }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", lifecycleFetch);
    const oneTimeForm = new FormData();
    oneTimeForm.set("id", "9");
    await expect(
      actions.switchSourceToOneTime!({
        request: new Request("http://afterword.test", { method: "POST", body: oneTimeForm }),
      } as never),
    ).resolves.toEqual({
      message: "Source changed to a one-time import; a fresh scan is queued.",
      job_id: u(1),
      delta: {
        sourcePatch: {
          id: 9,
          lifecycle: "one_time",
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
    });

    const permanentForm = new FormData();
    permanentForm.set("id", "9");
    await expect(
      actions.switchSourceToPermanent!({
        request: new Request("http://afterword.test", { method: "POST", body: permanentForm }),
      } as never),
    ).resolves.toEqual({
      message: "Source changed to a permanent feed; a fresh scan is queued.",
      job_id: u(2),
      delta: {
        sourcePatch: {
          id: 9,
          lifecycle: "permanent",
        },
      },
    });

    // markRead, toggleSource, toggleDefault, connectGoodreads, editSource, configureSourceFilters
    const remainingFetch = vi
      .fn()
      // markRead
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 41,
            job_id: u(3),
            read_metadata_job_id: u(4),
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      // toggleSource
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 9, enabled: 1, job_id: u(5) }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      // toggleDefault
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 1, enabled: 1, job_id: u(6) }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      // connectGoodreads: PUT /api/settings/goodreads-rss, POST /api/import/goodreads/rss
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ saved: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ imported: 6, job_id: u(7) }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      // editSource: GET /api/sources, POST /api/sources/preview, PUT /api/sources/9
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify([
            {
              id: 9,
              name: "Old Feed",
              url: "https://old.example/rss",
              kind: "web",
              enabled: 1,
              is_default: 0,
              is_custom: true,
              lifecycle: "permanent",
              filters: { include_genres: [], exclude_genres: [] },
              last_status: null,
              last_scanned_at: null,
            },
          ]),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ count: 5, url: "https://new.example/rss" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 9, job_id: u(8) }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      // configureSourceFilters: GET /api/sources, POST /api/sources/preview, PUT /api/sources/9
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify([
            {
              id: 9,
              name: "New Feed",
              url: "https://new.example/rss",
              kind: "web",
              enabled: 1,
              is_default: 0,
              is_custom: true,
              lifecycle: "permanent",
              filters: { include_genres: [], exclude_genres: [] },
              last_status: null,
              last_scanned_at: null,
            },
          ]),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ count: 4, raw_count: 5 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ id: 9, job_id: u(9) }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", remainingFetch);

    const markReadForm = new FormData();
    markReadForm.set("id", "41");
    await expect(
      actions.markRead!({
        request: new Request("http://afterword.test", { method: "POST", body: markReadForm }),
      } as never),
    ).resolves.toEqual({
      message: "Marked Read and added to your history.",
      delta: {
        books: [{ id: 41, status: "read" }],
      },
      job_id: u(3),
      job_ids: [u(3), u(4)],
    });

    const toggleSourceForm = new FormData();
    toggleSourceForm.set("id", "9");
    await expect(
      actions.toggleSource!({
        request: new Request("http://afterword.test", { method: "POST", body: toggleSourceForm }),
      } as never),
    ).resolves.toEqual({
      message: "Source preference updated.",
      reloadWorkspace: false,
      delta: {
        sourcePatch: { id: 9, enabled: 1 },
        sourceToggle: {
          id: 9,
          enabled: 1,
          isDefault: false,
          demotedCandidates: 0,
          affectedRecommended: 0,
          purgedDemo: 0,
        },
      },
      job_id: u(5),
    });

    await expect(
      actions.toggleDefault!({
        request: new Request("http://afterword.test", { method: "POST" }),
      } as never),
    ).resolves.toEqual({
      message: "Upcoming-book source updated.",
      reloadWorkspace: false,
      delta: {
        profile: { default_source_enabled: 1 },
        sourceToggle: {
          id: 1,
          enabled: 1,
          isDefault: true,
          demotedCandidates: 0,
          affectedRecommended: 0,
          purgedDemo: 0,
        },
      },
      job_id: u(6),
    });

    const goodreadsForm = new FormData();
    goodreadsForm.set("url", "https://www.goodreads.com/review/list_rss/12345");
    await expect(
      actions.connectGoodreads!({
        request: new Request("http://afterword.test", { method: "POST", body: goodreadsForm }),
      } as never),
    ).resolves.toEqual({
      message: "Saved and synced 6 books from Goodreads. Automatic sync runs nightly at 02:00 UTC.",
      reloadWorkspace: true,
      job_id: u(7),
    });

    const editForm = new FormData();
    editForm.set("id", "9");
    editForm.set("label", "New Feed");
    editForm.set("url", "https://new.example/rss");
    await expect(
      actions.editSource!({
        request: new Request("http://afterword.test", { method: "POST", body: editForm }),
      } as never),
    ).resolves.toEqual({
      message:
        "Source updated; a fresh scan is queued (5 books detected). Earlier books stay attributed to this source.",
      delta: {
        sourceUpsert: {
          id: 9,
          name: "New Feed",
          label: "New Feed",
          url: "https://new.example/rss",
          kind: "web",
          enabled: 1,
          is_default: 0,
          is_custom: true,
          lifecycle: "permanent",
          filters: { include_genres: [], exclude_genres: [] },
          last_status: null,
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
      job_id: u(8),
    });

    const filterForm = new FormData();
    filterForm.set("id", "9");
    filterForm.set("intent", "save");
    filterForm.set("includeGenres", "Fantasy");
    filterForm.set("excludeGenres", "");
    await expect(
      actions.configureSourceFilters!({
        request: new Request("http://afterword.test", { method: "POST", body: filterForm }),
      } as never),
    ).resolves.toEqual({
      message: "Source filters updated (4 books matched); a fresh scan is queued.",
      delta: {
        sourcePatch: {
          id: 9,
          filters: { include_genres: ["Fantasy"], exclude_genres: [] },
          last_scanned_at: null,
          last_attempted_at: null,
        },
      },
      job_id: u(9),
    });
  });

  it("includes synced shelf counts in CSV completion notices when unread shelves are imported", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 0,
            source: "goodreads_csv",
            shelves: { "to-read": 2, "currently-reading": 1 },
            job_id: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 0,
            source: "storygraph_csv",
            shelves: { "to-read": 1, "currently-reading": 0 },
            job_id: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 2,
            source: "goodreads_csv",
            shelves: { "to-read": 4, "currently-reading": 0 },
            job_id: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 0,
            source: "bookwyrm_csv",
            shelves: { "to-read": 1, "currently-reading": 1 },
            job_id: "job-bw-shelves",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "complete",
            error: null,
            result: '{"scored":2}',
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const makeCsvRequest = (name: string) => {
      const body = new FormData();
      body.set("file", new File(["Title,Author\nBook,Author\n"], name, { type: "text/csv" }));
      return new Request("http://afterword.test", { method: "POST", body });
    };

    await expect(
      actions.importCsv!({ request: makeCsvRequest("goodreads.csv") } as never),
    ).resolves.toEqual({
      message: "Synced 3 shelf books (2 to-read, 1 currently-reading) from Goodreads.",
      reloadWorkspace: true,
    });

    await expect(
      actions.importCsv!({ request: makeCsvRequest("storygraph.csv") } as never),
    ).resolves.toEqual({
      message: "Synced 1 shelf book (1 to-read) from The StoryGraph.",
      reloadWorkspace: true,
    });

    await expect(
      actions.importGoodreadsCsv!({ request: makeCsvRequest("mixed.csv") } as never),
    ).resolves.toEqual({
      message: "Imported 2 books and synced 4 shelf books (4 to-read) from Goodreads.",
      reloadWorkspace: true,
    });

    vi.useFakeTimers({ toNotFake: ["setImmediate", "clearImmediate"] });
    try {
      const bwPromise = actions.importCsv!({
        request: makeCsvRequest("bookwyrm.csv"),
      } as never);
      await advanceCsvJobTimers(bwPromise, 500);
      await expect(bwPromise).resolves.toEqual({
        message:
          "Synced 2 shelf books (1 to-read, 1 currently-reading) from BookWyrm and refreshed recommendations.",
        reloadWorkspace: true,
      });
    } finally {
      vi.useRealTimers();
    }

    fetchMock
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 0,
            source: "storygraph_csv",
            shelf_items: 2,
            job_id: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 1,
            source: "goodreads_csv",
            shelf_items: 1,
            job_id: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );

    await expect(
      actions.importCsv!({ request: makeCsvRequest("storygraph-count.csv") } as never),
    ).resolves.toEqual({
      message: "Synced 2 shelf books from The StoryGraph.",
      reloadWorkspace: true,
    });

    await expect(
      actions.importCsv!({ request: makeCsvRequest("goodreads-count.csv") } as never),
    ).resolves.toEqual({
      message: "Imported 1 book and synced 1 shelf book from Goodreads.",
      reloadWorkspace: true,
    });

    fetchMock
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 0,
            source: "bookwyrm_csv",
            shelves: { "to-read": 0, "currently-reading": 0, "did-not-finish": 1 },
            shelf_items: 1,
            job_id: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 1,
            source: "storygraph_csv",
            shelves: { "to-read": 2, "currently-reading": 1, "did-not-finish": 3 },
            shelf_items: 6,
            job_id: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );

    await expect(
      actions.importCsv!({ request: makeCsvRequest("bookwyrm-dnf.csv") } as never),
    ).resolves.toEqual({
      message: "Synced 1 shelf book (1 did-not-finish) from BookWyrm.",
      reloadWorkspace: true,
    });

    await expect(
      actions.importCsv!({ request: makeCsvRequest("storygraph-dnf.csv") } as never),
    ).resolves.toEqual({
      message:
        "Imported 1 book and synced 6 shelf books (2 to-read, 1 currently-reading, 3 did-not-finish) from The StoryGraph.",
      reloadWorkspace: true,
    });
  });

  it("previews CSV exports via previewCsv and forwards invalid_rating_mode with structured diagnostics on importCsv", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            source: "goodreads_csv",
            total_rows: 463,
            ready_to_import: 412,
            shelves: { "to-read": 30, "currently-reading": 8, "did-not-finish": 0 },
            shelf_items: 38,
            duplicates_merged: 6,
            skipped: 5,
            invalid_ratings: 2,
            importable_invalid_ratings: 2,
            unique_tags: 14,
            tagged_books: 96,
            items: [
              {
                title: "Dune",
                author: "Frank Herbert",
                rating: 5,
                read_at: "2024-01-10",
                tags: ["sci-fi-classics", "favorites"],
              },
            ],
            truncated_items: true,
            skip_reasons: [
              { row_number: 119, title: "The Left Hand of Darkness", reason: "Missing author", raw_value: "" },
            ],
            truncated_skips: false,
            invalid_rating_rows: [
              { row_number: 48, title: "Dune", reason: "Invalid rating 'six'", raw_value: "six" },
            ],
            truncated_invalid_ratings: false,
            duplicate_rows: [
              { row_number: 12, title: "Hyperion", reason: "Merged duplicate book", raw_value: "Dan Simmons" },
            ],
            truncated_duplicates: false,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 414,
            source: "goodreads_csv",
            shelves: { "to-read": 30, "currently-reading": 8, "did-not-finish": 0 },
            shelf_items: 38,
            job_id: null,
            total_rows: 463,
            duplicates_merged: 6,
            skipped: 5,
            invalid_ratings: 2,
            unique_tags: 14,
            tagged_books: 96,
            skip_reasons: [
              { row_number: 119, title: "The Left Hand of Darkness", reason: "Missing author", raw_value: "" },
            ],
            truncated_skips: false,
            invalid_rating_rows: [
              { row_number: 48, title: "Dune", reason: "Invalid rating 'six'", raw_value: "six" },
            ],
            truncated_invalid_ratings: false,
            duplicate_rows: [],
            truncated_duplicates: false,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const previewBody = new FormData();
    previewBody.set(
      "file",
      new File(["Title,Author\nDune,Frank Herbert\n"], "goodreads_library_export.csv", {
        type: "text/csv",
      }),
    );
    const previewRes = (await actions.previewCsv!({
      request: new Request("http://afterword.test", { method: "POST", body: previewBody }),
    } as never)) as {
      message: string;
      csvPreview: {
        provider: string;
        readyToImport: number;
        shelfItems: number;
        duplicatesMerged: number;
        skipped: number;
        invalidRatings: number;
        importableInvalidRatings: number;
        uniqueTags: number;
        taggedBooks: number;
        items: Array<{ title: string; tags?: string[] }>;
        truncatedItems?: boolean;
        invalidRatingRows: Array<{ rowNumber: number; title: string; reason: string }>;
      };
    };

    expect(fetchMock.mock.calls[0][0]).toBe("http://127.0.0.1:8000/api/import/csv/preview");
    expect(previewRes.message).toContain("14 custom tags across 96 books");
    expect(previewRes.csvPreview.provider).toBe("Goodreads");
    expect(previewRes.csvPreview.readyToImport).toBe(412);
    expect(previewRes.csvPreview.shelfItems).toBe(38);
    expect(previewRes.csvPreview.duplicatesMerged).toBe(6);
    expect(previewRes.csvPreview.skipped).toBe(5);
    expect(previewRes.csvPreview.invalidRatings).toBe(2);
    expect(previewRes.csvPreview.importableInvalidRatings).toBe(2);
    expect(previewRes.csvPreview.uniqueTags).toBe(14);
    expect(previewRes.csvPreview.taggedBooks).toBe(96);
    expect(previewRes.csvPreview.items[0].tags).toEqual(["sci-fi-classics", "favorites"]);
    expect(previewRes.csvPreview.truncatedItems).toBe(true);
    expect(previewRes.csvPreview.invalidRatingRows[0]).toMatchObject({
      rowNumber: 48,
      title: "Dune",
      reason: "Invalid rating 'six'",
    });

    const importBody = new FormData();
    importBody.set(
      "file",
      new File(["Title,Author\nDune,Frank Herbert\n"], "goodreads_library_export.csv", {
        type: "text/csv",
      }),
    );
    importBody.set("invalid_rating_mode", "import_unrated");
    const importRes = (await actions.importCsv!({
      request: new Request("http://afterword.test", { method: "POST", body: importBody }),
    } as never)) as {
      message: string;
      reloadWorkspace: boolean;
      csvImport: {
        imported: number;
        duplicatesMerged: number;
        skipped: number;
        invalidRatings: number;
        uniqueTags: number;
        taggedBooks: number;
      };
    };

    const forwardedForm = fetchMock.mock.calls[1][1]?.body as FormData;
    expect(forwardedForm.get("invalid_rating_mode")).toBe("import_unrated");
    expect(importRes.reloadWorkspace).toBe(true);
    expect(importRes.csvImport).toMatchObject({
      imported: 414,
      duplicatesMerged: 6,
      skipped: 5,
      invalidRatings: 2,
      uniqueTags: 14,
      taggedBooks: 96,
    });
  });

  it("forwards Bookward JSON provider label and structured collection counts on previewCsv and importCsv", async () => {
    const collections = {
      shortlist: 3,
      decisions: 2,
      challenges: 1,
      lists: 2,
      book_relationships: 4,
      book_components: 5,
      custom_field_definitions: 2,
      quotes: 6,
      completions: 3,
      awards: 2,
      companion_links: 1,
    };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            source: "bookward_json",
            needs_column_mapping: false,
            total_rows: 10,
            ready_to_import: 10,
            matched_existing: 4,
            matched_by_id: 4,
            new_books: 6,
            shelves: { "to-read": 0, "currently-reading": 0, "did-not-finish": 0 },
            shelf_items: 0,
            active_loans: 1,
            active_holds: 0,
            collections,
            duplicates_merged: 0,
            skipped: 0,
            invalid_ratings: 0,
            importable_invalid_ratings: 0,
            unique_tags: 0,
            tagged_books: 0,
            items: [
              {
                title: "The Left Hand of Darkness",
                author: "Ursula K. Le Guin",
                rating: 5,
                read_at: "2025-01-15",
              },
            ],
            truncated_items: false,
            skip_reasons: [],
            truncated_skips: false,
            invalid_rating_rows: [],
            truncated_invalid_ratings: false,
            duplicate_rows: [],
            truncated_duplicates: false,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 10,
            source: "bookward_json",
            shelves: { "to-read": 0, "currently-reading": 0, "did-not-finish": 0 },
            shelf_items: 0,
            active_loans: 1,
            active_holds: 0,
            collections,
            total_rows: 10,
            duplicates_merged: 0,
            skipped: 0,
            invalid_ratings: 0,
            unique_tags: 0,
            tagged_books: 0,
            job_id: "job-bw-json-1",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ id: "job-bw-json-1", status: "complete" }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const jsonBlob = JSON.stringify({ schema_version: 1, reads: [] });
    const previewBody = new FormData();
    previewBody.set(
      "file",
      new File([jsonBlob], "bookward-library.json", { type: "application/json" }),
    );
    const previewRes = (await actions.previewCsv!({
      request: new Request("http://afterword.test", { method: "POST", body: previewBody }),
    } as never)) as {
      message: string;
      csvPreview: {
        source: string;
        provider: string;
        matchedExisting?: number;
        matchedById?: number;
        newBooks?: number;
        collections?: typeof collections;
      };
    };

    expect(previewRes.message).toContain("Detected Bookward JSON");
    expect(previewRes.message).toContain("3 shortlist books");
    expect(previewRes.message).toContain("2 lists");
    expect(previewRes.message).toContain("6 quotes");
    expect(previewRes.csvPreview.source).toBe("bookward_json");
    expect(previewRes.csvPreview.provider).toBe("Bookward JSON");
    expect(previewRes.csvPreview.matchedExisting).toBe(4);
    expect(previewRes.csvPreview.matchedById).toBe(4);
    expect(previewRes.csvPreview.newBooks).toBe(6);
    expect(previewRes.csvPreview.collections).toEqual(collections);

    const importBody = new FormData();
    importBody.set(
      "file",
      new File([jsonBlob], "bookward-library.json", { type: "application/json" }),
    );
    const importRes = (await actions.importCsv!({
      request: new Request("http://afterword.test", { method: "POST", body: importBody }),
    } as never)) as {
      message: string;
      reloadWorkspace: boolean;
      csvImport: {
        source: string;
        provider: string;
        imported: number;
        collections?: typeof collections;
      };
    };

    expect(importRes.reloadWorkspace).toBe(true);
    expect(importRes.message).toContain("Imported 10 books from Bookward JSON");
    expect(importRes.message).toContain("3 shortlist books");
    expect(importRes.csvImport.source).toBe("bookward_json");
    expect(importRes.csvImport.provider).toBe("Bookward JSON");
    expect(importRes.csvImport.collections).toEqual(collections);
  });

  it("forwards column_map and conflict_mode on previewCsv and importCsv and normalizes column mapping metadata", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            source: "custom_csv",
            needs_column_mapping: true,
            detected_headers: ["Book Name", "Creator", "My Score"],
            sample_columns: [
              {
                header: "Book Name",
                samples: ["The Left Hand of Darkness", "Piranesi"],
                suggested_field: "title",
              },
              {
                header: "Creator",
                samples: ["Ursula K. Le Guin", "Susanna Clarke"],
                suggested_field: "author",
              },
              {
                header: "My Score",
                samples: ["5", "4.5"],
                suggested_field: "rating",
              },
            ],
            suggested_column_map: {
              "Book Name": "title",
              Creator: "author",
              "My Score": "rating",
            },
            total_rows: 2,
            ready_to_import: 0,
            matched_existing: 0,
            matched_by_id: 0,
            new_books: 0,
            shelves: {},
            shelf_items: 0,
            duplicates_merged: 0,
            skipped: 0,
            invalid_ratings: 0,
            importable_invalid_ratings: 0,
            items: [],
            skip_reasons: [],
            invalid_rating_rows: [],
            duplicate_rows: [],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            source: "custom_csv",
            needs_column_mapping: false,
            detected_headers: ["Book Name", "Creator", "My Score"],
            sample_columns: [
              {
                header: "Book Name",
                samples: ["The Left Hand of Darkness", "Piranesi"],
                suggested_field: "title",
              },
            ],
            applied_column_map: { "Book Name": "title", "My Score": "rating" },
            total_rows: 2,
            ready_to_import: 2,
            matched_existing: 1,
            matched_by_id: 1,
            new_books: 1,
            shelves: {},
            shelf_items: 0,
            duplicates_merged: 0,
            skipped: 0,
            invalid_ratings: 0,
            importable_invalid_ratings: 0,
            items: [{ title: "The Left Hand of Darkness", author: "", rating: 5 }],
            skip_reasons: [],
            invalid_rating_rows: [],
            duplicate_rows: [],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 2,
            source: "custom_csv",
            shelves: {},
            shelf_items: 0,
            job_id: "job-csv-mapped",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    // 1. Preview unrecognized headers
    const rawPreviewBody = new FormData();
    rawPreviewBody.set(
      "file",
      new File(["Book Name,Creator,My Score\nPiranesi,Susanna Clarke,5\n"], "libib.csv", {
        type: "text/csv",
      }),
    );
    const firstPreview = (await actions.previewCsv!({
      request: new Request("http://afterword.test", { method: "POST", body: rawPreviewBody }),
    } as never)) as {
      csvPreview: {
        needsColumnMapping?: boolean;
        detectedHeaders?: string[];
        sampleColumns?: Array<{ header: string; samples: string[]; suggestedField: string }>;
        suggestedColumnMap?: Record<string, string>;
      };
    };
    expect(firstPreview.csvPreview.needsColumnMapping).toBe(true);
    expect(firstPreview.csvPreview.detectedHeaders).toEqual(["Book Name", "Creator", "My Score"]);
    expect(firstPreview.csvPreview.sampleColumns?.[0]).toEqual({
      header: "Book Name",
      samples: ["The Left Hand of Darkness", "Piranesi"],
      suggestedField: "title",
    });
    expect(firstPreview.csvPreview.suggestedColumnMap).toEqual({
      "Book Name": "title",
      Creator: "author",
      "My Score": "rating",
    });

    // 2. Preview with column_map and conflict_mode forwarded
    const columnMapJson = JSON.stringify({ "Book Name": "title", "My Score": "rating" });
    const mappedPreviewBody = new FormData();
    mappedPreviewBody.set(
      "file",
      new File(["Book Name,Creator,My Score\nPiranesi,Susanna Clarke,5\n"], "libib.csv", {
        type: "text/csv",
      }),
    );
    mappedPreviewBody.set("column_map", columnMapJson);
    mappedPreviewBody.set("conflict_mode", "replace");
    const secondPreview = (await actions.previewCsv!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: mappedPreviewBody,
      }),
    } as never)) as {
      csvPreview: {
        readyToImport: number;
        matchedExisting?: number;
        matchedById?: number;
        newBooks?: number;
        appliedColumnMap?: Record<string, string>;
      };
    };
    const forwardedPreviewForm = fetchMock.mock.calls[1][1]?.body as FormData;
    expect(forwardedPreviewForm.get("column_map")).toBe(columnMapJson);
    expect(forwardedPreviewForm.get("conflict_mode")).toBe("replace");
    expect(secondPreview.csvPreview).toMatchObject({
      readyToImport: 2,
      matchedExisting: 1,
      matchedById: 1,
      newBooks: 1,
      appliedColumnMap: { "Book Name": "title", "My Score": "rating" },
    });

    // 3. Import with column_map and conflict_mode forwarded
    const importBody = new FormData();
    importBody.set(
      "file",
      new File(["Book Name,Creator,My Score\nPiranesi,Susanna Clarke,5\n"], "libib.csv", {
        type: "text/csv",
      }),
    );
    importBody.set("column_map", columnMapJson);
    importBody.set("conflict_mode", "fill_missing");
    await actions.importCsv!({
      request: new Request("http://afterword.test", { method: "POST", body: importBody }),
    } as never);
    const forwardedImportForm = fetchMock.mock.calls[2][1]?.body as FormData;
    expect(forwardedImportForm.get("column_map")).toBe(columnMapJson);
    expect(forwardedImportForm.get("conflict_mode")).toBe("fill_missing");

    // 4. Reject invalid conflict_mode before calling engine
    const badBody = new FormData();
    badBody.set(
      "file",
      new File(["Title,Author\nDune,Frank Herbert\n"], "books.csv", { type: "text/csv" }),
    );
    badBody.set("conflict_mode", "overwrite_everything");
    const badRes = (await actions.importCsv!({
      request: new Request("http://afterword.test", { method: "POST", body: badBody }),
    } as never)) as { status: number; data: { message: string } };
    expect(badRes.status).toBe(400);
    expect(badRes.data.message).toBe("Invalid conflict handling mode.");
  });

  it("includes synced shelf counts in connectGoodreads RSS notices when imported is 0 or mixed", async () => {
    const fetchMock = vi
      .fn()
      // 1) shelf-only RSS sync: PUT settings + POST rss
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ saved: true, configured: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 0,
            shelves: { "to-read": 5, "currently-reading": 2 },
            job_id: "job-rss-shelves",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      // 2) completed-only RSS sync with zero shelves: PUT settings + POST rss
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ saved: true, configured: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 1,
            shelves: { "to-read": 0, "currently-reading": 0 },
            job_id: "job-rss-reads",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const makeRssRequest = () => {
      const body = new FormData();
      body.set("url", "https://www.goodreads.com/review/list_rss/12345?key=secret&shelf=read");
      return new Request("http://afterword.test", { method: "POST", body });
    };

    await expect(
      actions.connectGoodreads!({ request: makeRssRequest() } as never),
    ).resolves.toEqual({
      message:
        "Saved and synced 7 shelf books (5 to-read, 2 currently-reading) from Goodreads. Automatic sync runs nightly at 02:00 UTC.",
      reloadWorkspace: true,
      job_id: "job-rss-shelves",
    });

    await expect(
      actions.connectGoodreads!({ request: makeRssRequest() } as never),
    ).resolves.toEqual({
      message:
        "Saved and synced 1 book from Goodreads. Automatic sync runs nightly at 02:00 UTC.",
      reloadWorkspace: true,
      job_id: "job-rss-reads",
    });

  });

  it("hydrates the selected Past decisions status page on direct SSR loads without recommendation attribution", async () => {
    const requestedPaths: string[] = [];
    const decisionItems = Array.from({ length: 24 }, (_, index) => ({
      id: index + 1,
      recommendation_run_id: "unexpected-run",
      title: `Deferred Book ${index + 1}`,
      author: "Reader",
      description: "",
      cover_url: "",
      source_url: `https://example.com/${index + 1}`,
      release_date: "2024-03-01",
      date_kind: "publication",
      genres: ["Fantasy"],
      score: 40,
      metadata_confidence: 0.9,
      explanation: [],
      status: "maybe_later",
      source_name: "Curated",
    }));
    const fetchMock = vi.fn().mockImplementation((input: string | URL | Request) => {
      const parsed = new URL(
        typeof input === "string"
          ? input
          : input instanceof URL
            ? input.toString()
            : input.url,
      );
      const pathWithQuery = `${parsed.pathname}${parsed.search}`;
      requestedPaths.push(pathWithQuery);
      if (parsed.pathname === "/api/recommendations") {
        return new Response(JSON.stringify(decisionItems), {
          status: 200,
          headers: {
            "content-type": "application/json",
            "x-bookward-has-more": "true",
          },
        });
      }
      if (parsed.pathname === "/api/overview") {
        return new Response(
          JSON.stringify({
            recommendations: [],
            decisions: [],
            history: [],
            sources: [],
            settings: {
              embedding_backend: "local",
              embedding_model: "hashing-768",
              embedding_url: "",
              embedding_api_key_set: false,
              librarr_url: "",
              librarr_api_key_set: false,
              librarr_media_type: "audiobook",
              digest: {},
            },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      throw new Error(`Unexpected fetch path: ${pathWithQuery}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = (await load({
      url: new URL("http://afterword.test/?view=decisions&filter=waiting"),
      locals: { user: null },
    } as never)) as {
      decision_slice: {
        status: string;
        items: Array<{
          recommendation_run_id: string;
          status: string;
          published_on: string | null;
        }>;
        has_more: boolean;
      };
    };

    expect(requestedPaths.sort()).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=decisions&filter=waiting",
      "/api/recommendations?status=waiting&limit=24&offset=0",
    ]);
    expect(result.decision_slice.status).toBe("waiting");
    expect(result.decision_slice.items).toHaveLength(24);
    expect(result.decision_slice.has_more).toBe(true);
    expect(result.decision_slice.items[0]).toMatchObject({
      status: "maybe_later",
      recommendation_run_id: "",
      published_on: "2024-03-01",
    });
  });

  it("hydrates ?source=<active_id> on SSR using an untracked sources overview in parallel with source-scoped recommendations", async () => {
    const requestedPaths: string[] = [];
    const fetchMock = vi.fn(async (input: string | URL) => {
      const parsed = new URL(typeof input === "string" ? input : input.toString());
      const pathWithQuery = `${parsed.pathname}${parsed.search}`;
      requestedPaths.push(pathWithQuery);
      if (parsed.pathname === "/api/recommendations") {
        return new Response(
          JSON.stringify([
            {
              id: 501,
              title: "Orbital Echo",
              author: "A. Author",
              description: "From Tor.com Sci-Fi",
              cover_url: "",
              source_url: "https://example.org/orbital-echo",
              release_date: "2025-02-01",
              date_kind: "publication",
              genres: ["Space Opera"],
              score: 91,
              explanation: ["Matches your sci-fi reads"],
              status: "recommended",
              source_id: 14,
              source_name: "Tor.com Sci-Fi",
              source_enabled: true,
              quality_status: "accepted",
            },
          ]),
          {
            status: 200,
            headers: {
              "content-type": "application/json",
              "x-bookward-has-more": "true",
              "x-bookward-recommendation-run": "run-source-14",
            },
          },
        );
      }
      if (parsed.pathname === "/api/overview") {
        return new Response(
          JSON.stringify({
            hydrated: { discover: false, saved: false, decisions: false, history: false },
            recommendations: [],
            decisions: [],
            history: [],
            sources: [
              {
                id: 1,
                name: "Bookward demo books",
                url: "",
                kind: "builtin",
                lifecycle: "permanent",
                enabled: 1,
                is_default: 1,
                filters: { include_genres: [], exclude_genres: [] },
              },
              {
                id: 14,
                name: "Tor.com Sci-Fi",
                url: "https://example.org/tor.xml",
                kind: "web",
                lifecycle: "permanent",
                enabled: 1,
                is_default: 0,
                filters: { include_genres: [], exclude_genres: [] },
              },
            ],
            settings: {
              embedding_backend: "local",
              embedding_model: "hashing-768",
              embedding_url: "",
              embedding_api_key_set: false,
              librarr_url: "",
              librarr_api_key_set: false,
              librarr_media_type: "audiobook",
              digest: {},
            },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      throw new Error(`Unexpected fetch path: ${pathWithQuery}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = (await load({
      url: new URL("http://afterword.test/?source=14"),
      locals: { user: null },
    } as never)) as {
      books: unknown[];
      recommendation_run_id: string;
      hydrated: { discover: boolean };
      discover_source_slice: {
        source_id: number;
        items: Array<{ id: number; title: string; recommendation_run_id: string }>;
        has_more: boolean;
        recommendation_run_id: string;
      } | null;
      discover_source_notice: unknown;
    };

    expect(requestedPaths.sort()).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false&include_recommendation_genres=true",
      "/api/recommendations?status=recommended&source_id=14&limit=24&offset=0",
    ]);
    expect(result.books).toEqual([]);
    expect(result.recommendation_run_id).toBe("");
    expect(result.hydrated.discover).toBe(true);
    expect(result.discover_source_notice).toBeNull();
    expect(result.discover_source_slice).toMatchObject({
      source_id: 14,
      has_more: true,
      recommendation_run_id: "run-source-14",
    });
    expect(result.discover_source_slice?.items).toHaveLength(1);
    expect(result.discover_source_slice?.items[0]).toMatchObject({
      id: 501,
      title: "Orbital Echo",
      recommendation_run_id: "run-source-14",
    });
  });

  it("returns discover_source_notice for paused, paused-default, and missing ?source= links while leaving digest mode untouched", async () => {
    const overviewPayload = {
      hydrated: { discover: false, saved: false, decisions: false, history: false },
      recommendations: [],
      decisions: [],
      history: [],
      sources: [
        {
          id: 1,
          name: "Bookward demo books",
          url: "",
          kind: "builtin",
          lifecycle: "permanent",
          enabled: 0,
          is_default: 1,
          filters: { include_genres: [], exclude_genres: [] },
        },
        {
          id: 19,
          name: "Paused Speculative Feed",
          url: "https://example.org/paused.xml",
          kind: "web",
          lifecycle: "permanent",
          enabled: 0,
          is_default: 0,
          filters: { include_genres: [], exclude_genres: [] },
        },
      ],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };
    const requestedPaths: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string | URL) => {
        const parsed = new URL(typeof input === "string" ? input : input.toString());
        requestedPaths.push(`${parsed.pathname}${parsed.search}`);
        if (parsed.pathname === "/api/overview") {
          return new Response(JSON.stringify(overviewPayload), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        }
        if (parsed.pathname === "/api/recommendations") {
          return new Response(JSON.stringify([]), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        }
        if (parsed.pathname === "/api/digest/preview") {
          return new Response(JSON.stringify({ items: [] }), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        }
        throw new Error(`Unexpected fetch path: ${parsed.pathname}${parsed.search}`);
      }),
    );

    const paused = (await load({
      url: new URL("http://afterword.test/?source=19"),
      locals: { user: null },
    } as never)) as {
      discover_source_slice: unknown;
      discover_source_notice: unknown;
    };
    expect(paused.discover_source_slice).toBeNull();
    expect(paused.discover_source_notice).toEqual({
      reason: "paused",
      source_id: 19,
      label: "Paused Speculative Feed",
    });

    const pausedDefault = (await load({
      url: new URL("http://afterword.test/?source=1"),
      locals: { user: null },
    } as never)) as {
      discover_source_slice: unknown;
      discover_source_notice: unknown;
    };
    expect(pausedDefault.discover_source_slice).toBeNull();
    expect(pausedDefault.discover_source_notice).toEqual({
      reason: "paused",
      source_id: 1,
      label: "Bookward demo books",
    });

    const missing = (await load({
      url: new URL("http://afterword.test/?source=999"),
      locals: { user: null },
    } as never)) as {
      discover_source_slice: unknown;
      discover_source_notice: unknown;
    };
    expect(missing.discover_source_slice).toBeNull();
    expect(missing.discover_source_notice).toEqual({
      reason: "missing",
      source_id: 999,
      label: null,
    });

    requestedPaths.length = 0;
    const digestWithSource = (await load({
      url: new URL("http://afterword.test/?view=discover&digest=1&source=19"),
      locals: { user: null },
    } as never)) as {
      discover_source_slice: unknown;
      discover_source_notice: unknown;
    };
    expect(digestWithSource.discover_source_slice).toBeNull();
    expect(digestWithSource.discover_source_notice).toBeNull();
    expect(
      requestedPaths.some((path) => path.includes("/api/recommendations")),
    ).toBe(false);
  });

  it("forwards view and filter to /api/overview, preserves Settings side-request degradation and fatal 503s, and supports Discover digest_period", async () => {
    const baseOverview = (overrides: Record<string, unknown> = {}) => ({
      counts: {
        reads: 9,
        candidates: 30,
        sources: 2,
        accepted_candidates: 24,
        recommended_candidates: 12,
        decision_candidates: 6,
        shortlist_candidates: 5,
      },
      hydrated: {
        discover: false,
        saved: false,
        decisions: false,
        history: false,
      },
      recommendations: [],
      decisions: [],
      history: [],
      sources: [
        {
          id: 1,
          name: "Curated",
          url: "builtin://curated",
          kind: "builtin",
          enabled: 1,
          is_default: 1,
        },
      ],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
      ...overrides,
    });

    const requestedPaths: string[] = [];
    const fetchMock = vi.fn().mockImplementation((input: string | URL | Request) => {
      const parsed = new URL(
        typeof input === "string"
          ? input
          : input instanceof URL
            ? input.toString()
            : input.url,
      );
      const pathWithQuery = `${parsed.pathname}${parsed.search}`;
      requestedPaths.push(pathWithQuery);
      if (parsed.pathname === "/api/overview") {
        const view = parsed.searchParams.get("view") ?? "discover";
        const tracked =
          parsed.searchParams.get("track_recommendations") !== "false";
        return Promise.resolve(
          new Response(
            JSON.stringify(
              baseOverview({
                recommendation_run_id:
                  view === "discover" && tracked ? "run-disc-1" : "",
                hydrated: {
                  discover: view === "discover" && tracked,
                  saved: view === "saved",
                  decisions:
                    view === "decisions" &&
                    parsed.searchParams.get("filter") !== "read",
                  history: view === "settings",
                },
                recommendations:
                  view === "discover"
                    ? [
                        {
                          id: 101,
                          title: "Discover Book",
                          author: "Author",
                          description: "",
                          cover_url: "",
                          source_url: "https://example.com/101",
                          release_date: null,
                          date_kind: "unknown",
                          genres: ["Sci-Fi"],
                          score: 93,
                          metadata_confidence: 0.9,
                          explanation: [],
                          status: "recommended",
                          source_id: 1,
                          source_name: "Curated",
                        },
                      ]
                    : [],
              }),
            ),
            { status: 200, headers: { "content-type": "application/json" } },
          ),
        );
      }
      if (parsed.pathname === "/api/backups") {
        return Promise.resolve(
          new Response(JSON.stringify({ detail: "Backup read failed" }), {
            status: 500,
            headers: { "content-type": "application/json" },
          }),
        );
      }
      if (parsed.pathname === "/api/candidates/quality") {
        return Promise.resolve(
          new Response(JSON.stringify({ detail: "Quality read failed" }), {
            status: 500,
            headers: { "content-type": "application/json" },
          }),
        );
      }
      if (parsed.pathname === "/api/digest/review") {
        return Promise.resolve(
          new Response(
            JSON.stringify({ found: true, ids: [101] }),
            { status: 200, headers: { "content-type": "application/json" } },
          ),
        );
      }
      throw new Error(`Unexpected fetch path: ${pathWithQuery}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    // 1. Sources load only requests view=sources overview
    requestedPaths.length = 0;
    const sourcesData = (await load({
      url: new URL("http://afterword.test/?view=sources"),
      locals: { user: null },
    } as never)) as {
      shortlistCount: number;
      hydrated: Record<string, boolean>;
      profile: { default_source_id: number | null };
    };
    expect(requestedPaths).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources",
    ]);
    expect(sourcesData.shortlistCount).toBe(5);
    expect(sourcesData.profile.default_source_id).toBe(1);
    expect(sourcesData.hydrated).toEqual({
      discover: false,
      saved: false,
      decisions: false,
      history: false,
    });

    // 2. Decisions with filter=read forwards view=decisions&filter=read
    requestedPaths.length = 0;
    const readHistoryData = (await load({
      url: new URL("http://afterword.test/?view=decisions&filter=read"),
      locals: { user: null },
    } as never)) as { hydrated: Record<string, boolean> };
    expect(requestedPaths).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=decisions&filter=read",
    ]);
    expect(readHistoryData.hydrated.decisions).toBe(false);

    // 3. Settings starts overview, /api/backups, /api/candidates/quality, and /api/digest/deliveries concurrently and degrades gracefully when side-requests fail
    requestedPaths.length = 0;
    const settingsData = (await load({
      url: new URL("http://afterword.test/?view=settings&digest_period=2026-W40"),
      locals: { user: null },
    } as never)) as {
      backupStatus: { backups: unknown[] };
      catalogQuality: { identifiers: { total: number } } | null;
      digestDeliveries: unknown[] | null;
      hydrated: Record<string, boolean>;
      digestReview: { requested: boolean };
    };
    expect(requestedPaths.sort()).toEqual([
      "/api/backups",
      "/api/candidates/quality",
      "/api/digest/deliveries",
      "/api/overview?recommendation_limit=24&decision_limit=24&view=settings",
    ]);
    expect(settingsData.hydrated.history).toBe(true);
    expect(settingsData.backupStatus.backups).toEqual([]);
    expect(settingsData.catalogQuality?.identifiers.total).toBe(0);
    expect(settingsData.digestDeliveries).toEqual([]);
    expect(settingsData.digestReview.requested).toBe(false);

    // 4. Discover with digest_period requests /api/digest/review and suppresses Discover run tracking on /api/overview
    requestedPaths.length = 0;
    const discoverDigest = (await load({
      url: new URL("http://afterword.test/?digest=1&digest_period=2026-W40"),
      locals: { user: null },
    } as never)) as {
      recommendation_run_id: string;
      digestReview: { requested: boolean; ids: number[] };
      hydrated: Record<string, boolean>;
    };
    expect(requestedPaths.sort()).toEqual([
      "/api/digest/review?period=2026-W40",
      "/api/overview?recommendation_limit=24&decision_limit=24&view=discover&track_recommendations=false",
    ]);
    expect(discoverDigest.recommendation_run_id).toBe("");
    expect(discoverDigest.hydrated.discover).toBe(false);
    expect(discoverDigest.digestReview).toMatchObject({
      requested: true,
      ids: [101],
    });

    // 5. Fatal overview failure still throws HTTP 503
    fetchMock.mockImplementationOnce(() =>
      Promise.resolve(
        new Response(JSON.stringify({ detail: "Database locked" }), {
          status: 500,
          headers: { "content-type": "application/json" },
        }),
      ),
    );
    let caughtError: unknown = null;
    try {
      await load({
        url: new URL("http://afterword.test/?view=saved"),
        locals: { user: null },
      } as never);
    } catch (err) {
      caughtError = err;
    }
    expect(isHttpError(caughtError, 503)).toBe(true);
  });

  it("formats createBackup timestamps for humans and forwards backupStatus deltas on createBackup and restoreBackup", async () => {
    const createdStatus = {
      enabled: true,
      interval_hours: 24,
      retention_count: 7,
      last_success_at: "2026-11-28T20:15:00+00:00",
      last_error: null,
      next_backup_at: "2026-11-29T20:15:00+00:00",
      backups: [
        {
          id: "bookward-20261128T201500Z-1234abcd",
          created_at: "2026-11-28T20:15:00+00:00",
          size_bytes: 524288,
          trigger: "manual",
          reads_count: 10,
          shortlist_count: 3,
          sources_count: 2,
        },
      ],
    };
    const restoredStatus = {
      ...createdStatus,
      backups: [
        {
          id: "bookward-20261128T201600Z-5678ef01",
          created_at: "2026-11-28T20:16:00+00:00",
          size_bytes: 530432,
          trigger: "safety",
          reads_count: 11,
          shortlist_count: 3,
          sources_count: 2,
        },
        ...createdStatus.backups,
      ],
    };
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            backup: createdStatus.backups[0],
            status: createdStatus,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            restored_backup: "bookward-20261128T201500Z-1234abcd",
            safety_backup: restoredStatus.backups[0],
            status: restoredStatus,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const created = (await actions.createBackup!({} as never)) as {
      message: string;
      delta?: { backupStatus: typeof createdStatus };
    };
    expect(created.message).toBe("Backup created (Nov 28, 2026, 8:15 PM UTC).");
    expect(created.message).not.toContain("2026-11-28T20:15:00");
    expect(created.delta).toEqual({ backupStatus: createdStatus });

    const restoreBody = new FormData();
    restoreBody.set("backupId", "bookward-20261128T201500Z-1234abcd");
    restoreBody.set("confirm", "RESTORE");
    const restored = (await actions.restoreBackup!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: restoreBody,
      }),
    } as never)) as {
      message: string;
      reloadWorkspace?: boolean;
      delta?: { backupStatus: typeof restoredStatus };
    };
    expect(restored.message).toBe(
      "Database restored. A safety backup of the previous database was created first.",
    );
    expect(restored.reloadWorkspace).toBe(true);
    expect(restored.delta).toEqual({ backupStatus: restoredStatus });
  });

  it("scopes recommendation_run_id to recommended items, suppresses preview impressions, and hydrates /api/digest/preview without digest_period", async () => {
    const overview = {
      recommendation_run_id: "run-discover-9000",
      recommendations: [
        {
          id: 101,
          recommendation_run_id: "run-discover-9000",
          title: "Unread Discover Pick",
          author: "Author One",
          description: "Summary",
          cover_url: "",
          source_url: "https://books.example/101",
          release_date: "2026-10-01",
          date_kind: "day",
          genres: ["Science Fiction"],
          score: 93,
          metadata_confidence: 0.9,
          explanation: ["Matches rated books"],
          status: "recommended",
          source_name: "Feed A",
        },
        {
          id: 102,
          recommendation_run_id: "run-stale-saved",
          title: "Already Shortlisted Pick",
          author: "Author Two",
          description: "Summary",
          cover_url: "",
          source_url: "https://books.example/102",
          release_date: "2026-10-02",
          date_kind: "day",
          genres: ["Fantasy"],
          score: 89,
          metadata_confidence: 0.9,
          explanation: ["Trusted list"],
          status: "saved",
          source_name: "Feed B",
        },
      ],
      decisions: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };
    const previewPayload = {
      period: "2026-W48",
      count: 1,
      minimum_score: 80,
      maximum_books: 5,
      items: [
        {
          id: 205,
          title: "Only-New Digest Preview Pick",
          author: "Author Three",
          description: "Fresh preview candidate not yet in digest_items",
          cover_url: "",
          source_url: "https://books.example/205",
          release_date: "2026-10-10",
          date_kind: "day",
          genres: ["Literary Fiction"],
          score: 88,
          metadata_confidence: 0.92,
          explanation: ["Clears digest threshold"],
          status: "recommended",
          source_name: "Feed C",
        },
      ],
    };
    const fetchMock = vi.fn().mockImplementation((input: string | URL) => {
      if (String(input).includes("/api/digest/preview")) {
        return new Response(JSON.stringify(previewPayload), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(JSON.stringify(overview), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const standardDiscover = (await load({
      url: new URL("http://afterword.test/?view=discover"),
      locals: { user: null },
    } as never)) as {
      recommendation_run_id: string;
      books: Array<{ id: number; status: string; recommendation_run_id: string }>;
    };
    expect(String(fetchMock.mock.calls[0][0])).toBe(
      "http://127.0.0.1:8000/api/overview?recommendation_limit=24&decision_limit=24&view=discover",
    );
    expect(standardDiscover.recommendation_run_id).toBe("run-discover-9000");
    expect(
      standardDiscover.books.map((book) => ({
        id: book.id,
        status: book.status,
        recommendation_run_id: book.recommendation_run_id,
      })),
    ).toEqual([
      {
        id: 101,
        status: "recommended",
        recommendation_run_id: "run-discover-9000",
      },
      {
        id: 102,
        status: "saved",
        recommendation_run_id: "run-stale-saved",
      },
    ]);

    fetchMock.mockClear();
    const loaded = (await load({
      url: new URL("http://afterword.test/?view=discover&digest=1"),
      locals: { user: null },
    } as never)) as {
      recommendation_run_id: string;
      hydrated: Record<string, boolean>;
      books: Array<{ id: number; status: string; recommendation_run_id: string }>;
      digestReview: { requested: boolean; ids: number[]; books: unknown[] };
      digestPreview: {
        requested: boolean;
        ids: number[];
        books: Array<{ id: number; title: string; recommendation_run_id: string }>;
      };
    };

    const calledUrls = fetchMock.mock.calls.map(([input]) => String(input));
    expect(calledUrls).toHaveLength(2);
    expect(
      calledUrls.some((u) =>
        u.includes(
          "/api/overview?recommendation_limit=24&decision_limit=24&view=discover&track_impressions=false",
        ),
      ),
    ).toBe(true);
    expect(calledUrls.some((u) => u.includes("track_recommendations=false"))).toBe(false);
    expect(calledUrls.some((u) => u.endsWith("/api/digest/preview"))).toBe(true);
    expect(calledUrls.some((u) => u.includes("/api/digest/review"))).toBe(false);
    expect(loaded.recommendation_run_id).toBe("");
    expect(loaded.hydrated.discover).toBe(true);
    expect(loaded.digestReview).toEqual({
      requested: false,
      ids: [],
      books: [],
    });
    expect(loaded.digestPreview.requested).toBe(true);
    expect(loaded.digestPreview.ids).toEqual([205]);
    expect(loaded.digestPreview.books.map((book) => ({
      id: book.id,
      title: book.title,
      recommendation_run_id: book.recommendation_run_id,
    }))).toEqual([
      {
        id: 205,
        title: "Only-New Digest Preview Pick",
        recommendation_run_id: "",
      },
    ]);
    expect(loaded.books.map((book) => ({
      id: book.id,
      status: book.status,
      recommendation_run_id: book.recommendation_run_id,
    }))).toEqual([
      {
        id: 101,
        status: "recommended",
        recommendation_run_id: "",
      },
      {
        id: 102,
        status: "saved",
        recommendation_run_id: "run-stale-saved",
      },
    ]);
  });

  it("maps engine source_filter_eligible onto decisions and forwards candidate_eligibility deltas on source filter edits and toggles", async () => {
    const overview = {
      counts: { reads: 2, candidates: 2, sources: 1, decision_candidates: 2 },
      recommendation_run_id: "run-unicode-1",
      recommendations: [],
      decisions: [
        {
          id: 507,
          title: "Schatten der Straße",
          author: "Clara Weiss",
          description: "A Berlin noir novel.",
          cover_url: "https://covers.example/507.jpg",
          source_url: "https://books.example/507",
          release_date: "2026-04-01",
          date_kind: "published",
          genres: ["Historische Straße"],
          score: 92,
          metadata_confidence: 0.94,
          explanation: ["From Berliner Literatur"],
          status: "rejected",
          source_id: 7,
          source_name: "Berliner Literatur",
          source_enabled: true,
          source_filter_eligible: true,
          quality_status: "accepted",
        },
        {
          id: 508,
          title: "Filtered Out",
          author: "Max Graf",
          description: "Excluded genre.",
          cover_url: "https://covers.example/508.jpg",
          source_url: "https://books.example/508",
          release_date: "2026-04-02",
          date_kind: "published",
          genres: ["Krimi"],
          score: 80,
          metadata_confidence: 0.9,
          explanation: ["From Berliner Literatur"],
          status: "rejected",
          source_id: 7,
          source_name: "Berliner Literatur",
          source_enabled: true,
          source_filter_eligible: false,
          quality_status: "accepted",
        },
      ],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify(overview), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ count: 1, raw_count: 2 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 7,
            job_id: "job-filter-1",
            candidate_eligibility: [
              {
                id: 507,
                source_id: 7,
                source_name: "Berliner Literatur",
                source_enabled: true,
                source_filter_eligible: false,
                quality_status: "accepted",
                explanation: ["From Berliner Literatur", "Matches your reading taste"],
              },
              {
                id: 508,
                source_id: 7,
                source_name: "Berliner Literatur",
                source_enabled: true,
                source_filter_eligible: true,
                quality_status: "accepted",
                explanation: ["From Berliner Literatur"],
              },
            ],
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 8,
            enabled: 1,
            demoted_candidates: 0,
            affected_recommended: 0,
            purged_demo: 0,
            candidate_eligibility: [
              {
                id: 507,
                source_id: 8,
                source_name: "Zweite Quelle",
                source_enabled: true,
                source_filter_eligible: true,
                quality_status: "accepted",
                explanation: ["From Zweite Quelle"],
              },
            ],
          }),
          {
            status: 200,
            headers: { "content-type": "application/json" },
          },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const loaded = (await load({
      url: new URL("http://afterword.test/?view=decisions"),
      locals: { user: null },
    } as never)) as {
      decisions: Array<{ id: number; source_filter_eligible?: boolean }>;
    };
    expect(
      loaded.decisions.map((item) => ({
        id: item.id,
        source_filter_eligible: item.source_filter_eligible,
      })),
    ).toEqual([
      { id: 507, source_filter_eligible: true },
      { id: 508, source_filter_eligible: false },
    ]);

    const filterBody = new FormData();
    filterBody.set("id", "7");
    filterBody.set("url", "https://books.example/berlin.xml");
    filterBody.set("currentUrl", "https://books.example/berlin.xml");
    filterBody.set("includeGenres", "Krimi");
    filterBody.set("excludeGenres", "STRASSE");
    const filterResult = (await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: filterBody,
      }),
    } as never)) as {
      delta?: { candidateEligibility?: unknown };
    };
    expect(filterResult.delta?.candidateEligibility).toEqual([
      {
        id: 507,
        source_id: 7,
        source_name: "Berliner Literatur",
        source_enabled: true,
        source_filter_eligible: false,
        quality_status: "accepted",
        explanation: ["From Berliner Literatur", "Matches your reading taste"],
        reason: "From Berliner Literatur · Matches your reading taste",
      },
      {
        id: 508,
        source_id: 7,
        source_name: "Berliner Literatur",
        source_enabled: true,
        source_filter_eligible: true,
        quality_status: "accepted",
        explanation: ["From Berliner Literatur"],
        reason: "From Berliner Literatur",
      },
    ]);

    const toggleBody = new FormData();
    toggleBody.set("id", "8");
    const toggleResult = (await actions.toggleSource!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: toggleBody,
      }),
    } as never)) as {
      delta?: { candidateEligibility?: unknown };
    };
    expect(toggleResult.delta?.candidateEligibility).toEqual([
      {
        id: 507,
        source_id: 8,
        source_name: "Zweite Quelle",
        source_enabled: true,
        source_filter_eligible: true,
        quality_status: "accepted",
        explanation: ["From Zweite Quelle"],
        reason: "From Zweite Quelle",
      },
    ]);
  });

  it("saves and tests keyless Ollama and OpenAI-compatible reranker modes", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            saved: true,
            checked: true,
            llm_rerank: {
              enabled: true,
              mode: "ollama",
              provider: "ollama",
              api_url: "http://ollama:11434",
              model: "qwen2.5:7b",
              api_key_set: false,
              last_status: "succeeded",
            },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ ok: true, model: "qwen2.5:7b" }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ saved: true, checked: true }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: "Private, loopback, and link-local addresses are not allowed",
          }),
          { status: 400, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const ollamaBody = new FormData();
    ollamaBody.set("enabled", "on");
    ollamaBody.set("mode", "ollama");
    ollamaBody.set("apiUrl", "");
    ollamaBody.set("model", "qwen2.5:7b");
    await expect(
      actions.configureLlmRerank!({
        request: new Request("http://afterword.test", {
          method: "POST",
          body: ollamaBody,
        }),
      } as never),
    ).resolves.toEqual({
      message: "LLM reranker settings saved and verified.",
      delta: {
        profile: {
          llm_rerank: {
            enabled: true,
            pairwise_enabled: false,
            mode: "ollama",
            provider: "ollama",
            api_url: "http://ollama:11434",
            model: "qwen2.5:7b",
            api_key_set: false,
            last_status: "succeeded",
            last_error: "",
            last_attempt_at: "",
            last_success_at: "",
            cooldown_until: "",
          },
        },
      },
    });
    expect(
      JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body)),
    ).toEqual({
      enabled: true,
      mode: "ollama",
      provider: "",
      api_url: "http://ollama:11434",
      model: "qwen2.5:7b",
      api_key: null,
      clear_api_key: false,
    });

    const ollamaTestBody = new FormData();
    ollamaTestBody.set("mode", "ollama");
    ollamaTestBody.set("apiUrl", "");
    ollamaTestBody.set("model", "qwen2.5:7b");
    await expect(
      actions.testLlmRerank!({
        request: new Request("http://afterword.test", {
          method: "POST",
          body: ollamaTestBody,
        }),
      } as never),
    ).resolves.toEqual({
      message: "LLM connection verified (qwen2.5:7b).",
    });

    const oaBody = new FormData();
    oaBody.set("enabled", "on");
    oaBody.set("mode", "openai-compatible");
    oaBody.set("apiUrl", "http://vllm:8000/v1");
    oaBody.set("model", "Qwen/Qwen2.5-7B-Instruct");
    await expect(
      actions.configureLlmRerank!({
        request: new Request("http://afterword.test", {
          method: "POST",
          body: oaBody,
        }),
      } as never),
    ).resolves.toEqual({
      message: "LLM reranker settings saved and verified.",
      delta: {
        profile: {
          llm_rerank: {
            enabled: true,
            pairwise_enabled: false,
            mode: "openai-compatible",
            provider: "openai-compatible",
            api_url: "http://vllm:8000/v1",
            model: "Qwen/Qwen2.5-7B-Instruct",
            api_key_set: false,
            last_status: "succeeded",
            last_error: "",
            last_attempt_at: "",
            last_success_at: "",
            cooldown_until: "",
          },
        },
      },
    });

    const blockedBody = new FormData();
    blockedBody.set("enabled", "on");
    blockedBody.set("mode", "openai-compatible");
    blockedBody.set("apiUrl", "http://127.0.0.1:8000/v1");
    blockedBody.set("model", "Qwen/Qwen2.5-7B-Instruct");
    const blocked = (await actions.configureLlmRerank!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: blockedBody,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(blocked.status).toBe(400);
    expect(blocked.data.message).toContain("Private, loopback");

    const invalidModeBody = new FormData();
    invalidModeBody.set("mode", "unsupported-mode");
    const invalidMode = (await actions.configureLlmRerank!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: invalidModeBody,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(invalidMode.status).toBe(400);
    expect(invalidMode.data.message).toBe("Choose a valid LLM reranker mode.");
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it("maps unreadable_secrets from overview settings and defaults safely when omitted or restore-fenced", async () => {
    const overviewWithUnreadable = {
      recommendations: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
        unreadable_secrets: ["librarr_api_key", "llm_rerank_api_key"],
      },
    };
    const fetchMock = vi.fn().mockImplementation(
      () =>
        new Response(JSON.stringify(overviewWithUnreadable), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const loaded = (await load({
      url: new URL("http://afterword.test/?view=settings"),
      locals: { user: null },
    } as never)) as { profile: { unreadable_secrets: string[] } };
    expect(loaded.profile.unreadable_secrets).toEqual([
      "librarr_api_key",
      "llm_rerank_api_key",
    ]);

    fetchMock.mockImplementation((input: RequestInfo | URL) => {
      const target = String(input);
      if (target.includes("/api/overview")) {
        return new Response(
          JSON.stringify({
            detail:
              "Profile database is unavailable because an interrupted restore has not been recovered. Restore a valid backup or ask an administrator to clear the restore journal.",
          }),
          { status: 503, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ backups: [] }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });

    const fenced = (await load({
      url: new URL("http://afterword.test/?view=settings"),
      locals: { user: null },
    } as never)) as {
      restoreFenced: boolean;
      digestDeliveries: unknown[];
      profile: { unreadable_secrets: string[] };
    };
    expect(fenced.restoreFenced).toBe(true);
    expect(fenced.digestDeliveries).toEqual([]);
    expect(fenced.profile.unreadable_secrets).toEqual([]);
  });

  it("posts retry_quarantined without clearing paused manual sweep state and forwards candidate_quality_recovery on Google Books key save", async () => {
    vi.useFakeTimers();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            job_id: "job-quarantine-retry-1",
            mode: "quarantine_retry",
            remaining: 3,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ status: "running", error: null, result: null }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ status: "running", error: null, result: null }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            saved: true,
            google_books_api_key_set: true,
            validation_status: "verified",
            validation_warning: "",
            job_ids: {
              metadata: "job-meta-21",
              read_metadata: "job-read-meta-22",
              candidate_quality_recovery: "job-quality-rec-23",
            },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const quarantineForm = new FormData();
    quarantineForm.set("retryQuarantined", "true");
    const quarantinePending = actions.retryCatalogAudit!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: quarantineForm,
      }),
    } as never);
    await vi.advanceTimersByTimeAsync(2 * 250);
    const quarantineResult = (await quarantinePending) as {
      message: string;
      job_id: string;
      pending: boolean;
      reloadWorkspace: boolean;
      delta: { catalogAuditPatch: Record<string, unknown> };
    };

    expect(quarantineResult).toEqual({
      message: "Quarantined book retry queued in bounded 50-book batches (3 books remaining).",
      job_id: "job-quarantine-retry-1",
      pending: true,
      reloadWorkspace: false,
      delta: {
        catalogAuditPatch: {
          status: "running",
          active: true,
          mode: "incremental",
          remaining: 3,
          job_id: "job-quarantine-retry-1",
          last_error: null,
        },
      },
    });
    expect("can_retry" in quarantineResult.delta.catalogAuditPatch).toBe(false);
    expect(JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body))).toEqual({
      retry_quarantined: true,
    });

    const keyForm = new FormData();
    keyForm.set("apiKey", acceptedFixtureApiKey);
    const keyResult = await actions.configureGoogleBooks!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: keyForm,
      }),
    } as never);
    expect(keyResult).toEqual({
      message: "Google Books API key verified and saved; metadata refresh queued.",
      delta: {
        profile: { google_books_api_key_set: true },
      },
      job_ids: ["job-meta-21", "job-read-meta-22", "job-quality-rec-23"],
    });
  });

  it("uses parsed preview.title when optional source label is blank and falls back to stripped hostname otherwise", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        Response.json({
          count: 4,
          url: "https://feeds.feedburner.com/tor-books",
          title: "  Tor.com\u0007 — Speculative   Book Reviews  ",
        }),
      )
      .mockResolvedValueOnce(Response.json({ id: 41, job_id: 9 }))
      .mockResolvedValueOnce(
        Response.json({
          count: 2,
          url: "https://substack.example/feed",
          title: "X",
        }),
      )
      .mockResolvedValueOnce(Response.json({ id: 42, job_id: 10 }));
    vi.stubGlobal("fetch", fetchMock);

    const blankWithTitle = new FormData();
    blankWithTitle.set("url", "https://feeds.feedburner.com/tor-books");
    blankWithTitle.set("label", "   ");
    const firstResult = await actions.source!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: blankWithTitle,
      }),
    } as never);
    expect(firstResult).toMatchObject({
      delta: {
        sourceUpsert: {
          id: 41,
          name: "Tor.com — Speculative Book Reviews",
          label: "Tor.com — Speculative Book Reviews",
          url: "https://feeds.feedburner.com/tor-books",
        },
      },
    });
    expect(fetchMock).toHaveBeenNthCalledWith(
      2,
      "http://127.0.0.1:8000/api/sources",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          name: "Tor.com — Speculative Book Reviews",
          url: "https://feeds.feedburner.com/tor-books",
          lifecycle: "permanent",
          filters: { include_genres: [], exclude_genres: [] },
        }),
      }),
    );

    const blankWithShortTitle = new FormData();
    blankWithShortTitle.set("url", "https://www.literaryhub.example./best-books");
    blankWithShortTitle.set("lifecycle", "one_time");
    const secondResult = await actions.source!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: blankWithShortTitle,
      }),
    } as never);
    expect(secondResult).toMatchObject({
      delta: {
        sourceUpsert: {
          id: 42,
          name: "literaryhub.example",
          label: "literaryhub.example",
          lifecycle: "one_time",
        },
      },
    });
    expect(fetchMock).toHaveBeenNthCalledWith(
      3,
      "http://127.0.0.1:8000/api/sources/preview",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify({
          url: "https://www.literaryhub.example./best-books",
          filters: { include_genres: [], exclude_genres: [] },
          lifecycle: "one_time",
        }),
      }),
    );
  });

  it("returns up to five normalized sample books on configureSourceFilters preview", async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce(
      Response.json({
        count: 6,
        raw_count: 9,
        url: "https://books.example/feed.xml",
        sample: [
          { title: "  Piranesi ", author: " Susanna Clarke " },
          { title: "The Spear Cuts Through Water", author: "Simon Jimenez" },
          { title: "The Saint of Bright Doors", author: "Vajra Chandrasekera" },
          { title: "Chain-Gang All-Stars", author: "Nana Kwame Adjei-Brenyah" },
          { title: "Anonymous Anthology", author: "Unknown author" },
          { title: "Sixth Book Beyond Cap", author: "Extra Writer" },
        ],
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const form = new FormData();
    form.set("id", "7");
    form.set("url", "https://books.example/feed.xml");
    form.set("currentUrl", "https://books.example/feed.xml");
    form.set("includeGenres", "Fantasy");
    form.set("intent", "preview");

    const result = await actions.configureSourceFilters!({
      request: new Request("http://afterword.test", { method: "POST", body: form }),
    } as never);
    expect(result).toEqual({
      message: "Preview matched 6 of 9 books.",
      sourcePreview: {
        id: 7,
        url: "https://books.example/feed.xml",
        count: 6,
        rawCount: 9,
        untaggedCount: 0,
        includeGenres: "Fantasy",
        excludeGenres: "",
        sample: [
          { title: "Piranesi", author: "Susanna Clarke" },
          { title: "The Spear Cuts Through Water", author: "Simon Jimenez" },
          { title: "The Saint of Bright Doors", author: "Vajra Chandrasekera" },
          { title: "Chain-Gang All-Stars", author: "Nana Kwame Adjei-Brenyah" },
          { title: "Anonymous Anthology", author: "" },
        ],
      },
    });
  });

  it("loads Settings digestDeliveries, validates cross-tab digest_period reloads, and ignores empty digest_period", async () => {
    const overview = {
      recommendations: [],
      decisions: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };
    const deliveries = [
      {
        id: "deliv-1",
        period_key: "2026-W47",
        channel: "discord",
        status: "sent",
        error: null,
        created_at: "2026-11-28 09:00:00",
        updated_at: "2026-11-28 09:00:00",
        sent_at: "2026-11-28 09:00:00",
      },
      {
        id: "deliv-2",
        period_key: "2026-W47",
        channel: "email",
        status: "sent",
        error: null,
        created_at: "2026-11-28 09:01:00",
        updated_at: "2026-11-28 09:01:00",
        sent_at: "2026-11-28 09:01:00",
      },
    ];
    const requestedPaths: string[] = [];
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const target = String(input);
      requestedPaths.push(target);
      if (target.includes("/api/digest/deliveries")) {
        return new Response(JSON.stringify({ deliveries }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      if (target.includes("/api/digest/review?period=2026-W47")) {
        return new Response(
          JSON.stringify({
            period: "2026-W47",
            found: true,
            ids: [301],
            items: [
              {
                id: 301,
                title: "Week 47 Digest Pick",
                author: "Author 47",
                description: "Summary",
                cover_url: "",
                source_url: "https://books.example/301",
                release_date: "2026-11-01",
                date_kind: "day",
                genres: ["Sci-Fi"],
                score: 91,
                metadata_confidence: 0.9,
                explanation: ["Digest match"],
                status: "recommended",
                source_name: "Feed A",
              },
            ],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(JSON.stringify(overview), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const settingsLoaded = (await load({
      url: new URL("http://afterword.test/?view=settings"),
      locals: { user: null },
    } as never)) as { digestDeliveries: typeof deliveries | null };
    expect(settingsLoaded.digestDeliveries).toEqual(deliveries);

    // Reloading on Shortlist while reviewing a digest validates and hydrates digestReview.
    requestedPaths.length = 0;
    const savedReload = (await load({
      url: new URL("http://afterword.test/?view=saved&digest=1&digest_period=2026-W47"),
      locals: { user: null },
    } as never)) as {
      digestReview: { requested: boolean; ids: number[]; books: Array<{ id: number }> };
      digestPreview: { requested: boolean };
    };
    expect(savedReload.digestReview.requested).toBe(true);
    expect(savedReload.digestReview.ids).toEqual([301]);
    expect(savedReload.digestReview.books.map((b) => b.id)).toEqual([301]);
    expect(savedReload.digestPreview.requested).toBe(false);

    // Empty digest_period query parameter skips both /api/digest/review and /api/digest/preview.
    requestedPaths.length = 0;
    const emptyPeriod = (await load({
      url: new URL("http://afterword.test/?view=discover&digest=1&digest_period="),
      locals: { user: null },
    } as never)) as {
      digestReview: { requested: boolean };
      digestPreview: { requested: boolean };
    };
    expect(emptyPeriod.digestReview.requested).toBe(false);
    expect(emptyPeriod.digestPreview.requested).toBe(false);
    expect(requestedPaths.some((p) => p.includes("/api/digest/review"))).toBe(false);
    expect(requestedPaths.some((p) => p.includes("/api/digest/preview"))).toBe(false);  });
  it("treats skipped rebuildEmbeddings completions as pending work when followup_job_id exists and chains 75-book retryCatalogAudit handoffs", async () => {
    const fetchMock = vi
      .fn()
      // 1) POST /api/embeddings/rebuild
      .mockResolvedValueOnce(
        Response.json({ job_id: "11111111-1111-4111-8111-111111111111" }),
      )
      // 2) GET /api/jobs/11111111... -> complete with skipped + followup_job_id
      .mockResolvedValueOnce(
        Response.json({
          id: "11111111-1111-4111-8111-111111111111",
          kind: "rebuild_embeddings",
          status: "complete",
          result: JSON.stringify({
            embeddings: 0,
            scored: 0,
            skipped: "superseded_embedding_target",
            followup_job_id: "22222222-2222-4222-8222-222222222222",
          }),
        }),
      )
      // 3) POST /api/embeddings/rebuild (skipped without followup_job_id)
      .mockResolvedValueOnce(
        Response.json({ job_id: "33333333-3333-4333-8333-333333333333" }),
      )
      // 4) GET /api/jobs/33333333... -> complete with skipped and no followup_job_id
      .mockResolvedValueOnce(
        Response.json({
          id: "33333333-3333-4333-8333-333333333333",
          kind: "rebuild_embeddings",
          status: "complete",
          result: JSON.stringify({
            embeddings: 0,
            scored: 0,
            skipped: "superseded_by_queued_job",
          }),
        }),
      )
      // 5) POST /api/candidates/audit (75 quarantined books retry)
      .mockResolvedValueOnce(
        Response.json({
          job_id: "44444444-4444-4444-8444-444444444444",
          mode: "incremental",
          retry_quarantined: true,
          remaining: 75,
        }),
      )
      // 6) GET /api/jobs/44444444... -> batch 1 complete with 25 remaining, followup_job_id, score_job_id
      .mockResolvedValueOnce(
        Response.json({
          id: "44444444-4444-4444-8444-444444444444",
          kind: "candidate_quality_recovery",
          status: "complete",
          result: JSON.stringify({
            audited: 50,
            remaining: 25,
            followup_job_id: "55555555-5555-4555-8555-555555555555",
            score_job_id: "66666666-6666-4666-8666-666666666666",
            quality_summary: {
              statuses: [
                { quality_status: "accepted", count: 50 },
                { quality_status: "quarantine", count: 25 },
              ],
              identifiers: { total: 75, with_isbn13: 50, with_catalog_match: 50 },
              flags: {},
              version: "candidate-quality-v6",
              audit: {
                status: "queued",
                active: true,
                mode: "incremental",
                last_mode: null,
                batch_size: 50,
                subbatch_size: 10,
                remaining: 25,
                quarantined_remaining: 25,
                progress: 0,
                started_at: null,
                completed_at: null,
                job_id: "55555555-5555-4555-8555-555555555555",
                last_error: null,
                can_retry: false,
              },
            },
          }),
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const chainedRebuild = await actions.rebuildEmbeddings!({} as never);
    expect(chainedRebuild).toEqual({
      message: "Embedding rebuild is still running (22222222).",
      job_id: "22222222-2222-4222-8222-222222222222",
      pending: true,
      reloadWorkspace: false,
    });

    const skippedWithoutFollowup = await actions.rebuildEmbeddings!({} as never);
    expect(skippedWithoutFollowup).toEqual({
      message: "Embedding rebuild was superseded by a newer update.",
      reloadWorkspace: false,
    });

    const retryBatch = await actions.retryCatalogAudit!({} as never);
    expect(retryBatch).toMatchObject({
      message:
        "Catalog audit retry batch finished; 25 books remaining in the background.",
      reloadWorkspace: false,
      job_id: "55555555-5555-4555-8555-555555555555",
      job_ids: [
        "55555555-5555-4555-8555-555555555555",
        "66666666-6666-4666-8666-666666666666",
      ],
    });
  });

  it("reports 'Book matching settings saved.' when configureEmbeddings skips live verification and verifies standalone testEmbeddings without queuing rebuilds", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            saved: true,
            embedding: { ok: true, checked: false, model: "qwen3-embedding:0.6b" },
            rebuild_job_id: null,
            settings: {
              embedding_backend: "ollama",
              embedding_model: "qwen3-embedding:0.6b",
              embedding_url: "http://ollama:11434",
              embedding_api_key_set: false,
            },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            ok: true,
            checked: true,
            backend: "ollama",
            model: "qwen3-embedding:0.6b",
            dimensions: 1024,
            latency_ms: 19,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: "Embedding connection test failed: HTTP 401: invalid_api_key",
          }),
          { status: 502, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: "Embedding connection test failed: HTTP 429: rate limit exceeded",
          }),
          { status: 502, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const unchangedBody = new FormData();
    unchangedBody.set("backend", "ollama");
    unchangedBody.set("model", "qwen3-embedding:0.6b");
    unchangedBody.set("url", "http://ollama:11434");
    const unchangedSaved = await actions.configureEmbeddings!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: unchangedBody,
      }),
    } as never);
    expect(unchangedSaved).toEqual({
      message: "Book matching settings saved.",
      delta: {
        profile: {
          embedding_backend: "ollama",
          embedding_model: "qwen3-embedding:0.6b",
          embedding_url: "http://ollama:11434",
          embedding_api_key_set: false,
        },
      },
    });

    const testBody = new FormData();
    testBody.set("backend", "ollama");
    testBody.set("model", "qwen3-embedding:0.6b");
    testBody.set("url", "");
    const tested = await actions.testEmbeddings!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: testBody,
      }),
    } as never);
    expect(tested).toEqual({
      message:
        "Embedding connection verified (qwen3-embedding:0.6b · 1024 dimensions · 19 ms).",
    });
    expect(fetchMock.mock.calls[1][0]).toBe(
      "http://127.0.0.1:8000/api/settings/embeddings/test",
    );
    expect(
      JSON.parse(String((fetchMock.mock.calls[1][1] as RequestInit).body)),
    ).toEqual({
      backend: "ollama",
      model: "qwen3-embedding:0.6b",
      url: "http://ollama:11434",
      api_key: null,
      clear_api_key: false,
    });

    const failedAuthBody = new FormData();
    failedAuthBody.set("backend", "openai-compatible");
    failedAuthBody.set("model", "text-embedding-3-small");
    failedAuthBody.set("url", "https://api.openai.com/v1");
    const failed401 = (await actions.testEmbeddings!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: failedAuthBody,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(failed401.status).toBe(502);
    expect(failed401.data.message).toContain("HTTP 401: invalid_api_key");

    const failed429 = (await actions.testEmbeddings!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: failedAuthBody,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(failed429.status).toBe(502);
    expect(failed429.data.message).toContain("HTTP 429: rate limit exceeded");
  });

  it("tests Librarr connections via ?/testLibrar without mutating saved settings", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            ok: true,
            checked: true,
            media_type: "audiobook",
            latency_ms: 23,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: "Librarr rejected the API key (HTTP 401).",
          }),
          { status: 401, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: "Librarr connection test failed: connection refused",
          }),
          { status: 502, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const okForm = new FormData();
    okForm.set("url", "http://librarr:5050");
    okForm.set("apiKey", "librarr-k1");
    okForm.set("mediaType", "audiobook");
    const ok = await actions.testLibrar!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: okForm,
      }),
    } as never);
    expect(ok).toEqual({
      message: "Librarr connection verified (audiobook · 23 ms).",
    });
    expect(fetchMock.mock.calls[0][0]).toBe(
      "http://127.0.0.1:8000/api/settings/librarr/test",
    );
    expect(
      JSON.parse(String((fetchMock.mock.calls[0][1] as RequestInit).body)),
    ).toEqual({
      url: "http://librarr:5050",
      api_key: "librarr-k1",
      media_type: "audiobook",
    });

    const badForm = new FormData();
    badForm.set("url", "http://librarr:5050");
    badForm.set("apiKey", "wrong-k1");
    badForm.set("mediaType", "audiobook");
    const failed = (await actions.testLibrar!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: badForm,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(failed.status).toBe(401);
    expect(failed.data.message).toContain("HTTP 401");

    const unreachableForm = new FormData();
    unreachableForm.set("url", "http://librarr:5050");
    unreachableForm.set("apiKey", "librarr-k1");
    unreachableForm.set("mediaType", "ebook");
    const failed502 = (await actions.testLibrar!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: unreachableForm,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(failed502.status).toBe(502);
    expect(failed502.data.message).toBe(
      "Librarr connection test failed: connection refused",
    );
  });

  it("reports singular and plural source error counts when a sync completes with errors", async () => {
    vi.useFakeTimers();
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ job_id: "sync-err-1" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "complete",
            error: null,
            result: JSON.stringify({ errors: ["Feed timed out"] }),
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ job_id: "sync-err-2" }), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            status: "complete",
            error: null,
            result: JSON.stringify({ errors: ["Feed timed out", "404 Not Found"] }),
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const singlePromise = actions.runSync!({} as never);
    await vi.advanceTimersByTimeAsync(500);
    await expect(singlePromise).resolves.toEqual({
      message: "Sources refreshed with 1 source needing attention.",
      reloadWorkspace: true,
    });

    const multiPromise = actions.runSync!({} as never);
    await vi.advanceTimersByTimeAsync(500);
    await expect(multiPromise).resolves.toEqual({
      message: "Sources refreshed with 2 sources needing attention.",
      reloadWorkspace: true,
    });
  })

  it("reports reactivated paused feeds and candidate eligibility deltas across source and OPML actions", async () => {
    const eligibilityPatch = [
      {
        id: 77,
        source_id: 14,
        source_name: "Reactivated Locus",
        source_enabled: true,
        source_filter_eligible: true,
        explanation: ["From Reactivated Locus"],
        reason: "From Reactivated Locus",
      },
    ];
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            count: 5,
            url: "https://locus.example/feed.xml",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 14,
            reactivated: true,
            job_id: "job-source-reactivate-14",
            source: {
              id: 14,
              name: "Reactivated Locus",
              url: "https://locus.example/feed.xml",
              enabled: 1,
              kind: "web",
              is_default: 0,
              lifecycle: "permanent",
              filters: { include_genres: ["science fiction"], exclude_genres: [] },
              last_status: "ok:9",
              last_scanned_at: "2026-10-10T12:00:00Z",
              last_attempted_at: "2026-10-10T12:00:00Z",
            },
            candidate_eligibility: eligibilityPatch,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 0,
            reactivated: 2,
            duplicates: 1,
            skipped: 0,
            skip_reasons: [],
            job_id: "job-opml-reactivate-only",
            candidate_eligibility: eligibilityPatch,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            imported: 1,
            reactivated: 1,
            duplicates: 0,
            skipped: 0,
            skip_reasons: [],
            job_id: "job-opml-mixed",
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);

    const sourceForm = new FormData();
    sourceForm.set("label", "Reactivated Locus");
    sourceForm.set("url", "https://locus.example/feed.xml");
    sourceForm.set("includeGenres", "science fiction");
    const sourceResult = await actions.source!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: sourceForm,
      }),
    } as never);
    expect(sourceResult).toEqual({
      message:
        "Permanent source reactivated; a fresh scan is queued (5 books detected).",
      delta: {
        sourceUpsert: {
          id: 14,
          name: "Reactivated Locus",
          label: "Reactivated Locus",
          url: "https://locus.example/feed.xml",
          enabled: 1,
          kind: "web",
          is_default: 0,
          is_custom: true,
          lifecycle: "permanent",
          filters: { include_genres: ["science fiction"], exclude_genres: [] },
          last_status: "ok:9",
          last_scanned_at: "2026-10-10T12:00:00Z",
          last_attempted_at: "2026-10-10T12:00:00Z",
        },
        sourceToggle: {
          id: 14,
          enabled: 1,
          isDefault: false,
          demotedCandidates: 0,
          affectedRecommended: 0,
          purgedDemo: 0,
        },
        candidateEligibility: eligibilityPatch,
      },
      job_id: "job-source-reactivate-14",
      source_id: 14,
    });

    const xml =
      '<opml version="2.0"><body><outline xmlUrl="https://locus.example/feed.xml"/></body></opml>';
    const opmlOnlyReactivated = new FormData();
    opmlOnlyReactivated.set(
      "file",
      new File([xml], "reactivate.opml", { type: "application/xml" }),
    );
    const reactivatedRes = await actions.importOpml!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: opmlOnlyReactivated,
      }),
    } as never);
    expect(reactivatedRes).toEqual({
      message:
        "Reactivated 2 paused permanent sources (1 duplicate); background scan queued.",
      job_id: "job-opml-reactivate-only",
      reloadWorkspace: true,
      delta: {
        candidateEligibility: eligibilityPatch,
      },
      opmlImport: {
        imported: 0,
        reactivated: 2,
        duplicates: 1,
        skipped: 0,
        skipReasons: [],
      },
    });

    const opmlMixed = new FormData();
    opmlMixed.set(
      "file",
      new File([xml], "mixed.opml", { type: "application/xml" }),
    );
    opmlMixed.set("lifecycle", "one_time");
    const mixedRes = await actions.importOpml!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: opmlMixed,
      }),
    } as never);
    expect(mixedRes).toEqual({
      message:
        "Added 1 one-time import and reactivated 1 paused one-time import; background scan queued.",
      job_id: "job-opml-mixed",
      reloadWorkspace: true,
      opmlImport: {
        imported: 1,
        reactivated: 1,
        duplicates: 0,
        skipped: 0,
        skipReasons: [],
      },
    });
  })

  it("clears unreadable NYT and LibraryThing API keys while disabling LibraryThing when enabled", async () => {
    const requests: Array<{ url: string; method: string; body: unknown }> = [];
    const fetchMock = vi.fn().mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      const body = typeof init?.body === "string" ? JSON.parse(init.body) : null;
      requests.push({ url, method, body });

      if (url.endsWith("/api/settings/nyt") && method === "PUT") {
        return new Response(
          JSON.stringify({ saved: true, api_key_set: false }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.endsWith("/api/associations/settings") && method === "GET") {
        return new Response(
          JSON.stringify({
            openlibrary_enabled: true,
            openlibrary_contact: "reader@example.com",
            librarything_enabled: true,
            librarything_api_key_set: false,
            google_books_api_key_set: true,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.endsWith("/api/associations/settings") && method === "PUT") {
        if (body?.librarything_enabled && !body?.librarything_api_key) {
          return new Response(
            JSON.stringify({
              detail: "LibraryThing API key is required when the provider is enabled",
            }),
            { status: 400, headers: { "content-type": "application/json" } },
          );
        }
        return new Response(
          JSON.stringify({
            saved: true,
            associations: {
              openlibrary_enabled: Boolean(body?.openlibrary_enabled),
              openlibrary_contact: String(body?.openlibrary_contact ?? ""),
              librarything_enabled: false,
              librarything_api_key_set: false,
              google_books_api_key_set: true,
            },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ detail: "Unexpected route" }), {
        status: 404,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const nytCleared = (await actions.clearNytKey!({} as never)) as {
      message: string;
      reloadWorkspace: boolean;
      delta: { profile: { nyt_api_key_set: boolean } };
    };
    expect(nytCleared).toEqual({
      message: "New York Times Books API key cleared.",
      reloadWorkspace: false,
      delta: {
        profile: {
          nyt_api_key_set: false,
        },
      },
    });
    expect(requests[0]).toEqual({
      url: expect.stringMatching(/\/api\/settings\/nyt$/),
      method: "PUT",
      body: { api_key: "" },
    });

    const ltCleared = (await actions.clearLibraryThingKey!({} as never)) as {
      message: string;
      reloadWorkspace: boolean;
      delta: {
        profile: {
          associations: {
            openlibrary_enabled: boolean;
            openlibrary_contact: string;
            librarything_enabled: boolean;
            librarything_api_key_set: boolean;
            google_books_api_key_set: boolean;
          };
        };
      };
    };
    expect(ltCleared).toEqual({
      message: "LibraryThing API key cleared and recommendations provider disabled.",
      reloadWorkspace: false,
      delta: {
        profile: {
          associations: {
            openlibrary_enabled: true,
            openlibrary_contact: "reader@example.com",
            librarything_enabled: false,
            librarything_api_key_set: false,
            google_books_api_key_set: true,
          },
        },
      },
    });
    expect(requests[2]).toEqual({
      url: expect.stringMatching(/\/api\/associations\/settings$/),
      method: "PUT",
      body: {
        openlibrary_enabled: true,
        openlibrary_contact: "reader@example.com",
        librarything_enabled: false,
        librarything_api_key: "",
        google_books_api_key: null,
      },
    });
  });

  it("validates searchBook empty query and returns catalog search results", async () => {
    const requests: Array<{ url: string; method: string }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        requests.push({ url, method: init?.method ?? "GET" });
        return new Response(
          JSON.stringify({
            query: "Dune",
            results: [
              {
                title: "Dune",
                author: "Frank Herbert",
                description: "Set on Arrakis.",
                cover_url: "https://covers.openlibrary.org/b/id/123456-M.jpg",
                genres: ["science fiction"],
                release_date: "1965-01-01",
                date_kind: "year",
                publish_year: 1965,
                isbn13: "9780441172719",
                isbn10: "",
                provider: "openlibrary",
                provider_id: "/works/OL893415W",
                library_status: "read",
                library_rating: 5,
                candidate_id: 42,
              },
            ],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }),
    );

    const emptyForm = new FormData();
    const emptyRes = (await actions.searchBook!({
      request: new Request("http://localhost/?/searchBook", {
        method: "POST",
        body: emptyForm,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(emptyRes.status).toBe(400);
    expect(requests).toHaveLength(0);

    const queryForm = new FormData();
    queryForm.set("q", "Dune");
    const okRes = (await actions.searchBook!({
      request: new Request("http://localhost/?/searchBook", {
        method: "POST",
        body: queryForm,
      }),
    } as never)) as {
      message: string;
      bookSearch: {
        query: string;
        results: Array<{ title: string; library_status?: string | null; candidate_id?: number | null }>;
      };
    };
    expect(requests).toHaveLength(1);
    expect(requests[0].url).toMatch(/\/api\/check-book\/search\?q=Dune&limit=5$/);
    expect(okRes.bookSearch.query).toBe("Dune");
    expect(okRes.bookSearch.results).toHaveLength(1);
    expect(okRes.bookSearch.results[0].library_status).toBe("read");
    expect(okRes.bookSearch.results[0].candidate_id).toBe(42);
  });

  it("validates checkBook title-without-author with HTTP 400 and forwards ISBN-only, candidate_id, and metadata", async () => {
    const requests: Array<{ url: string; method: string; body: unknown }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        requests.push({
          url,
          method: init?.method ?? "GET",
          body: init?.body ? JSON.parse(String(init.body)) : null,
        });
        return new Response(
          JSON.stringify({
            candidate_id: 77,
            candidate_status: "checked",
            title: "Dune",
            author: "Frank Herbert",
            description: "Set on Arrakis.",
            cover_url: "",
            genres: ["science fiction"],
            release_date: "1965-01-01",
            date_kind: "year",
            isbn13: "9780441172719",
            isbn10: "",
            score: 48.0,
            verdict: "Mixed fit",
            explanation: ["Shares science fiction themes with your read history."],
            has_reads: true,
            library_status: "read",
            library_rating: 5,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }),
    );

    const missingAll = new FormData();
    const emptyRes = (await actions.checkBook!({
      request: new Request("http://localhost/?/checkBook", {
        method: "POST",
        body: missingAll,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(emptyRes.status).toBe(400);
    expect(emptyRes.data.message.toLowerCase()).toContain("isbn");

    const titleOnly = new FormData();
    titleOnly.set("title", "Dune");
    const titleOnlyRes = (await actions.checkBook!({
      request: new Request("http://localhost/?/checkBook", {
        method: "POST",
        body: titleOnly,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(titleOnlyRes.status).toBe(400);
    expect(titleOnlyRes.data.message.toLowerCase()).toContain("author");
    expect(titleOnlyRes.data.message.toLowerCase()).toContain("isbn");
    expect(requests).toHaveLength(0);

    const isbnOnly = new FormData();
    isbnOnly.set("isbn", "9780441172719");
    const isbnRes = (await actions.checkBook!({
      request: new Request("http://localhost/?/checkBook", {
        method: "POST",
        body: isbnOnly,
      }),
    } as never)) as {
      message: string;
      bookCheck: {
        candidate_id: number;
        title: string;
        release_date?: string | null;
        isbn13?: string;
        library_status?: string | null;
        library_rating?: number | null;
      };
    };
    expect(requests).toHaveLength(1);
    expect(requests[0]).toEqual({
      url: expect.stringMatching(/\/api\/check-book$/),
      method: "POST",
      body: { title: "", author: "", isbn: "9780441172719" },
    });
    expect(isbnRes.bookCheck.candidate_id).toBe(77);
    expect(isbnRes.bookCheck.title).toBe("Dune");
    expect(isbnRes.bookCheck.release_date).toBe("1965-01-01");
    expect(isbnRes.bookCheck.isbn13).toBe("9780441172719");
    expect(isbnRes.bookCheck.library_status).toBe("read");
    expect(isbnRes.bookCheck.library_rating).toBe(5);
    expect(isbnRes.message).toBe("Dune: Mixed fit (ranking score 48).");
    expect(isbnRes.message).not.toContain("%");
  });

  it("rejects checksum-invalid ISBNs in searchBook and checkBook before calling the engine and omits numeric scores when has_reads is false", async () => {
    const requests: Array<{ url: string; method: string }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        requests.push({ url: String(input), method: init?.method ?? "GET" });
        return new Response(
          JSON.stringify({
            candidate_id: 88,
            matched_candidate_id: null,
            candidate_status: "checked",
            title: "Dune",
            author: "Frank Herbert",
            description: "",
            cover_url: "",
            genres: [],
            score: null,
            verdict: "Add read books to personalize",
            explanation: ["Import or mark a few books as read to personalize match scores."],
            has_reads: false,
            library_status: null,
            library_rating: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }),
    );

    const badSearchForm = new FormData();
    badSearchForm.set("q", "9780441172710");
    const badSearchRes = (await actions.searchBook!({
      request: new Request("http://localhost/?/searchBook", {
        method: "POST",
        body: badSearchForm,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(badSearchRes.status).toBe(400);
    expect(badSearchRes.data.message.toLowerCase()).toContain("checksum");

    const badCheckForm = new FormData();
    badCheckForm.set("isbn", "0441172710");
    const badCheckRes = (await actions.checkBook!({
      request: new Request("http://localhost/?/checkBook", {
        method: "POST",
        body: badCheckForm,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(badCheckRes.status).toBe(400);
    expect(badCheckRes.data.message.toLowerCase()).toContain("checksum");
    expect(requests).toHaveLength(0);

    const unscoredForm = new FormData();
    unscoredForm.set("title", "Dune");
    unscoredForm.set("author", "Frank Herbert");
    const unscoredRes = (await actions.checkBook!({
      request: new Request("http://localhost/?/checkBook", {
        method: "POST",
        body: unscoredForm,
      }),
    } as never)) as { message: string; bookCheck: { score: number | null; has_reads: boolean } };
    expect(requests).toHaveLength(1);
    expect(unscoredRes.message).toBe("Dune: Add read books to personalize.");
    expect(unscoredRes.message).not.toContain("%");
    expect(unscoredRes.message).not.toContain("0");
    expect(unscoredRes.bookCheck.score).toBeNull();
  });

  it("forwards run_id from markRead FormData to the engine and omits it when blank", async () => {
    const requests: Array<{ url: string; method: string; body: Record<string, unknown> }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        requests.push({
          url,
          method: init?.method ?? "GET",
          body: init?.body ? JSON.parse(String(init.body)) : {},
        });
        return new Response(
          JSON.stringify({
            id: 401,
            read_id: 901,
            status: "read",
            rating: 5,
            read_at: "2026-10-15",
            read: {
              id: 901,
              title: "Orbital",
              author: "Samantha Harvey",
              rating: 5,
              read_at: "2026-10-15",
              genres: ["Literary Fiction"],
              source: "bookward",
            },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }),
    );

    const withRunId = new FormData();
    withRunId.set("id", "401");
    withRunId.set("rating", "5");
    withRunId.set("read_at", "2026-10-15");
    withRunId.set("run_id", "run-rank-12");
    await actions.markRead!({
      request: new Request("http://localhost/?/markRead", {
        method: "POST",
        body: withRunId,
      }),
    } as never);

    const withoutRunId = new FormData();
    withoutRunId.set("id", "401");
    withoutRunId.set("rating", "4");
    withoutRunId.set("read_at", "2026-10-15");
    withoutRunId.set("run_id", "   ");
    await actions.markRead!({
      request: new Request("http://localhost/?/markRead", {
        method: "POST",
        body: withoutRunId,
      }),
    } as never);

    expect(requests).toHaveLength(2);
    expect(requests[0].url).toMatch(/\/api\/recommendations\/401\/read$/);
    expect(requests[0].body).toEqual({
      rating: 5,
      read_at: "2026-10-15",
      run_id: "run-rank-12",
    });
    expect(requests[1].body).toEqual({
      rating: 4,
      read_at: "2026-10-15",
    });
  });

  it("passes track_impressions=false to /api/digest/review on SvelteKit data reloads and preserves shortlist run_id", async () => {
    const calledUrls: string[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        calledUrls.push(url);
        if (url.includes("/api/digest/review")) {
          return new Response(
            JSON.stringify({
              period: "2026-W40",
              found: true,
              recommendation_run_id: url.includes("track_impressions=false") ? "" : "run-digest-1",
              ids: [301],
              items: [
                {
                  id: 301,
                  title: "Digest Pick",
                  author: "Author",
                  description: "Desc",
                  cover_url: "",
                  source_url: "https://books.example/301",
                  release_date: "2026-10-01",
                  date_kind: "day",
                  genres: ["Sci-Fi"],
                  score: 90,
                  metadata_confidence: 0.9,
                  explanation: ["Match"],
                  status: "recommended",
                  source_name: "Feed",
                },
              ],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        return new Response(
          JSON.stringify({
            counts: { reads: 1, candidates: 2, sources: 1 },
            recommendation_run_id: "run-discover-latest",
            recommendations: [
              {
                id: 101,
                title: "Discover Pick",
                author: "A",
                description: "",
                cover_url: "",
                source_url: "",
                release_date: "",
                date_kind: "unknown",
                genres: [],
                score: 85,
                metadata_confidence: 0.8,
                explanation: [],
                status: "recommended",
                source_name: "Feed",
              },
              {
                id: 102,
                title: "Shortlist Pick",
                author: "B",
                description: "",
                cover_url: "",
                source_url: "",
                release_date: "",
                date_kind: "unknown",
                genres: [],
                score: 80,
                metadata_confidence: 0.8,
                explanation: [],
                status: "saved",
                recommendation_run_id: "run-original-save",
                source_name: "Feed",
              },
            ],
            history: [],
            sources: [],
            settings: {
              embedding_backend: "local",
              embedding_model: "hashing-768",
              embedding_url: "",
              embedding_api_key_set: false,
              librarr_url: "",
              librarr_api_key_set: false,
              librarr_media_type: "audiobook",
              digest: {},
            },
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }),
    );

    const initial = (await load({
      url: new URL("http://afterword.test/?view=discover&digest_period=2026-W40"),
      locals: { user: null },
      isDataRequest: false,
    } as never)) as {
      books: Array<{ id: number; status: string; recommendation_run_id?: string }>;
    };
    expect(
      calledUrls.some(
        (u) =>
          u.includes("/api/digest/review?period=2026-W40") &&
          !u.includes("track_impressions=false"),
      ),
    ).toBe(true);
    expect(initial.books.find((b) => b.id === 102)?.recommendation_run_id).toBe(
      "run-original-save",
    );

    calledUrls.length = 0;
    await load({
      url: new URL("http://afterword.test/?view=discover&digest_period=2026-W40"),
      locals: { user: null },
      isDataRequest: true,
    } as never);
    expect(
      calledUrls.some(
        (u) =>
          u.includes("/api/digest/review?period=2026-W40") &&
          u.includes("track_impressions=false"),
      ),
    ).toBe(true);

    calledUrls.length = 0;
    await load({
      url: new URL("http://afterword.test/?digest=1&digest_period=2026-W40"),
      locals: { user: null },
      isDataRequest: false,
      request: new Request(
        "http://afterword.test/?digest=1&digest_period=2026-W40&x-sveltekit-invalidated=1",
      ),
    } as never);
    expect(
      calledUrls.some(
        (u) =>
          u.includes("/api/digest/review?period=2026-W40") &&
          u.includes("track_impressions=false"),
      ),
    ).toBe(true);
  });

  it("previews rating picks server-side and sends only selected keys and the list name for import", async () => {
    const book = {
      key: "0123456789abcdef0123", title: "Dune", author: "Frank Herbert",
      reason: "You rated another book by this author highly.",
      genres: ["science fiction"], matched_content_warnings: ["war"],
    };
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json({ items: [{ ...book, privateField: 123 }] }))
      .mockResolvedValueOnce(Response.json({ id: 41, imported: 1, job_id: 26 }));
    vi.stubGlobal("fetch", fetchMock);
    const preview = await actions.previewRatingPicks!({} as never);
    expect(fetchMock.mock.calls[0][0]).toContain("/api/sources/ratings/preview");
    expect(fetchMock.mock.calls[0][1].method).toBe("POST");
    expect(preview).toEqual({ ratingPicks: [book], message: "1 suggestion ready to review." });
    const form = new FormData();
    form.set("name", "  My picks  ");
    form.set("fromRatings", "1");
    form.append("ratingBook", book.key);
    form.set("text", "Different title by A. Reader");
    const imported = await actions.pasteSource!({
      request: new Request("http://afterword.test/?/pasteSource", { method: "POST", body: form }),
    } as never);
    expect(fetchMock.mock.calls[1][0]).toMatch(/\/api\/sources\/ratings$/);
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ name: "My picks", keys: [book.key] });
    expect(imported).toEqual({
      message: "Imported 1 book from My picks.", job_id: "26",
      ratingListImport: { id: 41, name: "My picks", imported: 1 },
    });
  });

  it("rejects empty, invalid or repeated rating picks and preserves stale suggestion errors", async () => {
    const key = "a".repeat(20);
    const fetchMock = vi.fn().mockResolvedValue(
      Response.json({ detail: "Your suggestions changed." }, { status: 409 }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const submit = (keys: string[]) => {
      const form = new FormData();
      form.set("fromRatings", "1");
      for (const k of keys) form.append("ratingBook", k);
      return actions.pasteSource!({
        request: new Request("http://afterword.test/?/pasteSource", { method: "POST", body: form }),
      } as never);
    };
    for (const keys of [[], ["invalid"], [key, key], Array.from({ length: 21 }, (_, i) => String(i).padStart(20, "0"))]) {
      expect(await submit(keys)).toMatchObject({ status: 400, data: { ratingPicksError: true } });
    }
    expect(fetchMock).not.toHaveBeenCalled();
    expect(await submit([key])).toMatchObject({
      status: 409, data: { ratingPicksError: true, message: "Your suggestions changed." },
    });
  });

  it("returns job_id, delta.sourceUpsert, and pastedSourceImport from pasteSource", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          id: 42,
          imported: 2,
          job_id: "11111111-2222-3333-4444-555555555555",
          source: {
            id: 42,
            name: "NYT Notable Books 2026",
            url: "pasted://abc123",
            enabled: 1,
            kind: "pasted",
            is_default: 0,
            is_custom: false,
            lifecycle: "one_time",
            filters: { include_genres: [], exclude_genres: [] },
            last_status: "ok:2",
            last_scanned_at: "2026-12-07T18:00:00Z",
            last_attempted_at: "2026-12-07T18:00:00Z",
          },
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const form = new FormData();
    form.set("name", "NYT Notable Books 2026");
    form.set("text", "1. The Fifth Season by N. K. Jemisin\n2. James — Percival Everett");

    const res = await actions.pasteSource!({
      request: new Request("http://afterword.test/?/pasteSource", {
        method: "POST",
        body: form,
      }),
    } as never);

    expect(res).toEqual({
      message: "Imported 2 books from NYT Notable Books 2026.",
      job_id: "11111111-2222-3333-4444-555555555555",
      delta: {
        sourceUpsert: {
          id: 42,
          name: "NYT Notable Books 2026",
          label: "NYT Notable Books 2026",
          url: "pasted://abc123",
          enabled: 1,
          kind: "pasted",
          is_default: 0,
          is_custom: false,
          lifecycle: "one_time",
          filters: { include_genres: [], exclude_genres: [] },
          last_status: "ok:2",
          last_scanned_at: "2026-12-07T18:00:00Z",
          last_attempted_at: "2026-12-07T18:00:00Z",
        },
      },
      pastedSourceImport: {
        id: 42,
        name: "NYT Notable Books 2026",
        imported: 2,
        skipped: 0,
        skipReasons: [],
      },
    });
  });

  it("forwards overrideMetadata on OPML import and omits scan notice when only paused feeds are added", async () => {
    let capturedOverride: FormDataEntryValue | null = null;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/api/sources/opml") && init?.method === "POST") {
          const form = init.body as FormData;
          capturedOverride = form.get("override_metadata");
          return new Response(
            JSON.stringify({
              imported: 2,
              imported_paused: 2,
              reactivated: 0,
              duplicates: 0,
              skipped: 0,
              skip_reasons: [],
              job_id: null,
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        return new Response(JSON.stringify({ detail: "Unexpected" }), { status: 404 });
      }),
    );

    const xml =
      '<opml version="2.0"><body><outline xmlUrl="https://paused.example/rss.xml"/></body></opml>';
    const form = new FormData();
    form.set("file", new File([xml], "paused.opml", { type: "application/xml" }));
    form.set("overrideMetadata", "1");

    const res = await actions.importOpml!({
      request: new Request("http://afterword.test", { method: "POST", body: form }),
    } as never);

    expect(capturedOverride).toBe("true");
    expect(res).toEqual({
      message: "Added 2 permanent sources (2 paused).",
      reloadWorkspace: true,
      opmlImport: {
        imported: 2,
        importedPaused: 2,
        duplicates: 0,
        skipped: 0,
        skipReasons: [],
      },
    });
  });

  it("executes bulkToggleSources in one request and returns sourceUpserts, sourceToggles, and reloadWorkspace when pausing demotes recommendations", async () => {
    let sentBody: unknown = null;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/api/sources/bulk-toggle") && init?.method === "PUT") {
          sentBody = JSON.parse(String(init.body));
          return new Response(
            JSON.stringify({
              enabled: 0,
              updated_ids: [11, 12],
              updated_count: 2,
              unchanged_count: 0,
              demoted_candidates: 3,
              affected_recommended: 3,
              purged_demo: 0,
              job_id: null,
              sources: [
                {
                  id: 11,
                  name: "Feed One",
                  url: "https://one.example/rss",
                  enabled: 0,
                  kind: "web",
                  is_default: 0,
                  is_custom: true,
                  lifecycle: "permanent",
                  filters: { include_genres: [], exclude_genres: [] },
                  last_status: "error:timeout",
                  last_scanned_at: null,
                  last_attempted_at: null,
                },
                {
                  id: 12,
                  name: "Feed Two",
                  url: "https://two.example/rss",
                  enabled: 0,
                  kind: "web",
                  is_default: 0,
                  is_custom: true,
                  lifecycle: "permanent",
                  filters: { include_genres: [], exclude_genres: [] },
                  last_status: "error:timeout",
                  last_scanned_at: null,
                  last_attempted_at: null,
                },
              ],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        return new Response(JSON.stringify({ detail: "Unexpected" }), { status: 404 });
      }),
    );

    const form = new FormData();
    form.set("enabled", "0");
    form.set("sourceIds", "11,12,11");

    const res = (await actions.bulkToggleSources!({
      request: new Request("http://afterword.test", { method: "POST", body: form }),
    } as never)) as {
      message: string;
      reloadWorkspace?: boolean;
      bulkSourceToggle?: { enabled: boolean; updatedCount: number };
      delta?: {
        sourceUpserts?: Array<{ id: number; enabled: number }>;
        sourceToggles?: Array<{ id: number; enabled: number }>;
      };
    };

    expect(sentBody).toEqual({ source_ids: [11, 12], enabled: false });
    expect(res.message).toBe("Paused 2 sources.");
    expect(res.reloadWorkspace).toBe(true);
    expect(res.bulkSourceToggle).toEqual({ enabled: false, updatedCount: 2 });
    expect(res.delta?.sourceUpserts?.map((s) => s.id)).toEqual([11, 12]);
    expect(res.delta?.sourceToggles?.map((t) => t.id)).toEqual([11, 12]);
  });

  it("previews, imports with skip reasons, appends, renames, and filters pasted lists without web URL checks", async () => {
    const requests: Array<{ url: string; method: string; body?: unknown }> = [];
    const pastedSource = {
      id: 42,
      name: "Spring List",
      url: "pasted://abc123",
      kind: "pasted",
      enabled: 1,
      weight: 1.0,
      is_default: 0,
      is_custom: false,
      lifecycle: "one_time",
      filters: { include_genres: [], exclude_genres: [] },
      last_status: "ok:2",
      last_scanned_at: "2026-06-01T00:00:00Z",
      last_attempted_at: "2026-06-01T00:00:00Z",
    };

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string | URL | Request, init?: RequestInit) => {
        const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
        const method = init?.method ?? "GET";
        const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
        requests.push({ url, method, body });

        if (url.endsWith("/api/sources/paste/preview")) {
          return new Response(
            JSON.stringify({
              matched: 2,
              total_lines: 3,
              skipped: 1,
              items: [
                { title: "James", author: "Percival Everett" },
                { title: "Piranesi", author: "Susanna Clarke" },
              ],
              skip_reasons: [
                { line: 2, text: "not a book", reason: "Unrecognized format" },
              ],
              truncated: false,
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (url.endsWith("/api/sources/paste")) {
          return new Response(
            JSON.stringify({
              id: 42,
              imported: 2,
              skipped: 1,
              skip_reasons: [
                { line: 2, text: "not a book", reason: "Unrecognized format" },
              ],
              total_lines: 3,
              job_id: "job-paste-1",
              source: pastedSource,
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (url.endsWith("/api/sources/42/append")) {
          return new Response(
            JSON.stringify({
              id: 42,
              added: 1,
              duplicates: 1,
              total: 3,
              skipped: 1,
              skip_reasons: [
                { line: 3, text: "bad line", reason: "Unrecognized format" },
              ],
              job_id: "job-append-1",
              source: { ...pastedSource, last_status: "ok:3" },
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (url.endsWith("/api/sources") && method === "GET") {
          return new Response(JSON.stringify([pastedSource]), {
            status: 200,
            headers: { "content-type": "application/json" },
          });
        }
        if (url.endsWith("/api/sources/42") && method === "PUT") {
          const updatedName = (body as { name?: string })?.name ?? pastedSource.name;
          const updatedFilters = (body as { filters?: typeof pastedSource.filters })?.filters ?? pastedSource.filters;
          return new Response(
            JSON.stringify({
              id: 42,
              name: updatedName,
              url: pastedSource.url,
              filters: updatedFilters,
              lifecycle: "one_time",
              job_id: (body as { filters?: unknown })?.filters ? "job-score-1" : null,
              source: { ...pastedSource, name: updatedName, filters: updatedFilters },
              candidate_eligibility: [],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        throw new Error(`Unexpected fetch: ${method} ${url}`);
      }),
    );

    // 1. previewPasteSource
    const previewBody = new FormData();
    previewBody.set("name", "Spring List");
    previewBody.set("text", "James — Percival Everett\nnot a book\nPiranesi (Susanna Clarke)");
    const previewRes = (await actions.previewPasteSource!({
      request: new Request("http://localhost/?/previewPasteSource", {
        method: "POST",
        body: previewBody,
      }),
    } as never)) as {
      message: string;
      pastedSourcePreview: {
        matched: number;
        totalLines: number;
        skipped: number;
        items: Array<{ title: string; author: string }>;
        skipReasons: Array<{ line: number; text: string; reason: string }>;
      };
    };
    expect(previewRes.pastedSourcePreview.matched).toBe(2);
    expect(previewRes.pastedSourcePreview.skipped).toBe(1);
    expect(previewRes.pastedSourcePreview.skipReasons[0]?.line).toBe(2);

    // 2. pasteSource includes skipped, skipReasons, and delta.sourceUpsert
    const pasteBody = new FormData();
    pasteBody.set("name", "Spring List");
    pasteBody.set("text", "James — Percival Everett\nnot a book\nPiranesi (Susanna Clarke)");
    const pasteRes = (await actions.pasteSource!({
      request: new Request("http://localhost/?/pasteSource", {
        method: "POST",
        body: pasteBody,
      }),
    } as never)) as {
      message: string;
      job_id?: string;
      delta?: { sourceUpsert?: { id: number; kind: string } };
      pastedSourceImport: {
        id: number;
        imported: number;
        skipped: number;
        skipReasons: Array<{ line: number; text: string; reason: string }>;
      };
    };
    expect(pasteRes.pastedSourceImport.imported).toBe(2);
    expect(pasteRes.pastedSourceImport.skipped).toBe(1);
    expect(pasteRes.pastedSourceImport.skipReasons).toHaveLength(1);
    expect(pasteRes.delta?.sourceUpsert?.id).toBe(42);
    expect(pasteRes.job_id).toBe("job-paste-1");

    // 2b. pasteSource caps skipReasons at 20 entries and 140-char snippets
    const prevFetch = globalThis.fetch;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            id: 43,
            imported: 1,
            skipped: 25,
            skip_reasons: Array.from({ length: 25 }, (_, i) => ({
              line: i + 2,
              text: "x".repeat(200),
              reason: "Unrecognized format",
            })),
            job_id: "job-paste-2",
            source: null,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        ),
      ),
    );
    try {
      const cappedBody = new FormData();
      cappedBody.set("name", "Capped List");
      cappedBody.set("text", "Stand by Me by Stephen King\nUnmatched");
      const cappedRes = (await actions.pasteSource!({
        request: new Request("http://localhost/?/pasteSource", {
          method: "POST",
          body: cappedBody,
        }),
      } as never)) as {
        pastedSourceImport: {
          skipped: number;
          skipReasons: Array<{ line: number; text: string; reason: string }>;
        };
      };
      expect(cappedRes.pastedSourceImport.skipped).toBe(25);
      expect(cappedRes.pastedSourceImport.skipReasons).toHaveLength(20);
      expect(cappedRes.pastedSourceImport.skipReasons[0]?.text).toHaveLength(140);
    } finally {
      vi.stubGlobal("fetch", prevFetch);
    }

    // 3. appendPastedSource
    const appendBody = new FormData();
    appendBody.set("id", "42");
    appendBody.set("text", "James — Percival Everett\nKindred (Octavia Butler)\nbad line");
    const appendRes = (await actions.appendPastedSource!({
      request: new Request("http://localhost/?/appendPastedSource", {
        method: "POST",
        body: appendBody,
      }),
    } as never)) as {
      message: string;
      job_id?: string;
      delta?: { sourceUpsert?: { id: number; last_status: string } };
      pastedSourceAppend: {
        id: number;
        added: number;
        duplicates: number;
        total: number;
        skipped: number;
      };
    };
    expect(appendRes.pastedSourceAppend.added).toBe(1);
    expect(appendRes.pastedSourceAppend.duplicates).toBe(1);
    expect(appendRes.pastedSourceAppend.skipped).toBe(1);
    expect(appendRes.delta?.sourceUpsert?.last_status).toBe("ok:3");
    expect(appendRes.job_id).toBe("job-append-1");

    // 4. editSource renames pasted list without URL validation or /api/sources/preview
    const editBody = new FormData();
    editBody.set("id", "42");
    editBody.set("label", "Renamed Spring List");
    const editRes = (await actions.editSource!({
      request: new Request("http://localhost/?/editSource", {
        method: "POST",
        body: editBody,
      }),
    } as never)) as {
      message: string;
      delta?: { sourceUpsert?: { id: number; label: string; url: string } };
    };
    expect(editRes.message).toContain("renamed");
    expect(editRes.delta?.sourceUpsert?.label).toBe("Renamed Spring List");
    expect(editRes.delta?.sourceUpsert?.url).toBe("pasted://abc123");

    // 5. configureSourceFilters updates genres on pasted list without /api/sources/preview
    const filterBody = new FormData();
    filterBody.set("id", "42");
    filterBody.set("includeGenres", "science fiction");
    filterBody.set("excludeGenres", "romance");
    filterBody.set("intent", "save");
    const filterRes = (await actions.configureSourceFilters!({
      request: new Request("http://localhost/?/configureSourceFilters", {
        method: "POST",
        body: filterBody,
      }),
    } as never)) as {
      message: string;
      job_id?: string;
      delta?: { sourceUpsert?: { filters: { include_genres: string[]; exclude_genres: string[] } } };
    };
    expect(filterRes.delta?.sourceUpsert?.filters).toEqual({
      include_genres: ["science fiction"],
      exclude_genres: ["romance"],
    });
    expect(filterRes.job_id).toBe("job-score-1");
    expect(requests.some((req) => req.url.includes("/api/sources/preview"))).toBe(false);
  });

  it("configureExternalLinks handles native add fields, server validation, and two requests from the same starting page", async () => {
    const store = [
      {
        id: "worldcat",
        label: "WorldCat",
        url_template: "https://search.worldcat.org/search?q={query}",
        enabled: true,
      },
      {
        id: "open-library",
        label: "Open Library",
        url_template: "https://openlibrary.org/search?q={query}",
        enabled: true,
      },
    ];
    const engineCalls: Array<{ method: string; body: Record<string, unknown> }> = [];
    const fetchMock = vi.fn().mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.endsWith("/api/settings/external-links") && init?.method === "POST") {
        const body = JSON.parse(String(init.body ?? "{}")) as {
          operation: string;
          id?: string;
          label?: string;
          url_template?: string;
          enabled?: boolean;
        };
        engineCalls.push({ method: "POST", body });
        if (body.operation === "add") {
          const added = {
            id: "libby",
            label: body.label ?? "",
            url_template: body.url_template ?? "",
            enabled: true,
          };
          store.push(added);
          return new Response(
            JSON.stringify({
              changed: true,
              template: added,
              external_link_templates: [...store],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (body.operation === "toggle") {
          const idx = store.findIndex((item) => item.id === body.id);
          const target = idx >= 0 ? store[idx] : null;
          if (target) {
            store[idx] = {
              ...target,
              enabled: typeof body.enabled === "boolean" ? body.enabled : !target.enabled,
            };
          }
          return new Response(
            JSON.stringify({
              changed: Boolean(target),
              template: idx >= 0 ? store[idx] : null,
              external_link_templates: [...store],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (body.operation === "delete") {
          const idx = store.findIndex((item) => item.id === body.id);
          const removed = idx >= 0 ? store.splice(idx, 1)[0] : null;
          return new Response(
            JSON.stringify({
              changed: Boolean(removed),
              template: removed,
              external_link_templates: [...store],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
      }
      return new Response(JSON.stringify({ detail: "Unexpected request" }), {
        status: 500,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    // 1. Native invalid add submit fails in server action without hitting engine
    const invalidAdd = new FormData();
    invalidAdd.set("operation", "add");
    invalidAdd.set("label", "Bad Catalog");
    invalidAdd.set("urlTemplate", "http://catalog.example.org/search?q={query}");
    const invalidRes = (await actions.configureExternalLinks!({
      request: new Request("http://localhost/?/configureExternalLinks", {
        method: "POST",
        body: invalidAdd,
      }),
    } as never)) as {
      status: number;
      data: {
        message: string;
        externalLinkFormError?: string;
        externalLinkLabel?: string;
        externalLinkUrl?: string;
      };
    };
    expect(invalidRes.status).toBe(400);
    expect(invalidRes.data.externalLinkFormError).toContain("https://");
    expect(invalidRes.data.externalLinkLabel).toBe("Bad Catalog");
    expect(invalidRes.data.externalLinkUrl).toBe(
      "http://catalog.example.org/search?q={query}",
    );
    expect(engineCalls).toHaveLength(0);

    // 2. Native valid add submit sends operation + label + url_template (no templates JSON)
    const validAdd = new FormData();
    validAdd.set("operation", "add");
    validAdd.set("label", "Libby");
    validAdd.set("urlTemplate", "https://libbyapp.com/search/query-{query}/page-1");
    const addRes = (await actions.configureExternalLinks!({
      request: new Request("http://localhost/?/configureExternalLinks", {
        method: "POST",
        body: validAdd,
      }),
    } as never)) as {
      message: string;
      delta?: { profile?: { external_link_templates?: Array<{ id: string; enabled: boolean }> } };
    };
    expect(addRes.message).toBe("Added Libby lookup link.");
    expect(addRes.delta?.profile?.external_link_templates?.map((t) => t.id)).toEqual([
      "worldcat",
      "open-library",
      "libby",
    ]);

    // 3. Stale-tab toggle from the starting page only sends operation + id + enabled and keeps Libby
    const staleToggle = new FormData();
    staleToggle.set("operation", "toggle");
    staleToggle.set("id", "worldcat");
    staleToggle.set("enabled", "false");
    const toggleRes = (await actions.configureExternalLinks!({
      request: new Request("http://localhost/?/configureExternalLinks", {
        method: "POST",
        body: staleToggle,
      }),
    } as never)) as {
      message: string;
      delta?: { profile?: { external_link_templates?: Array<{ id: string; enabled: boolean }> } };
    };
    expect(toggleRes.message).toBe("Disabled WorldCat.");
    expect(toggleRes.delta?.profile?.external_link_templates).toEqual([
      {
        id: "worldcat",
        label: "WorldCat",
        url_template: "https://search.worldcat.org/search?q={query}",
        enabled: false,
      },
      {
        id: "open-library",
        label: "Open Library",
        url_template: "https://openlibrary.org/search?q={query}",
        enabled: true,
      },
      {
        id: "libby",
        label: "Libby",
        url_template: "https://libbyapp.com/search/query-{query}/page-1",
        enabled: true,
      },
    ]);

    // 4. Stale-tab delete from the starting page keeps Libby and WorldCat's disabled state
    const staleDelete = new FormData();
    staleDelete.set("operation", "delete");
    staleDelete.set("id", "open-library");
    const deleteRes = (await actions.configureExternalLinks!({
      request: new Request("http://localhost/?/configureExternalLinks", {
        method: "POST",
        body: staleDelete,
      }),
    } as never)) as {
      message: string;
      delta?: { profile?: { external_link_templates?: Array<{ id: string; enabled: boolean }> } };
    };
    expect(deleteRes.message).toBe("Deleted Open Library.");
    expect(
      deleteRes.delta?.profile?.external_link_templates?.map((t) => [t.id, t.enabled]),
    ).toEqual([
      ["worldcat", false],
      ["libby", true],
    ]);

    expect(engineCalls).toEqual([
      {
        method: "POST",
        body: {
          operation: "add",
          label: "Libby",
          url_template: "https://libbyapp.com/search/query-{query}/page-1",
        },
      },
      {
        method: "POST",
        body: {
          operation: "toggle",
          id: "worldcat",
          enabled: false,
        },
      },
      {
        method: "POST",
        body: {
          operation: "delete",
          id: "open-library",
        },
      },
    ]);
  });

  it("forwards exclude_genre to /api/overview for exclude-only Discover loads and to /api/recommendations for combined source or similar loads", async () => {
    const requestedPaths: string[] = [];
    const baseSources = [
      {
        id: 1,
        name: "Bookward demo books",
        url: "",
        kind: "builtin",
        lifecycle: "permanent",
        enabled: 1,
        is_default: 1,
        filters: { include_genres: [], exclude_genres: [] },
      },
      {
        id: 14,
        name: "Tor.com Sci-Fi",
        url: "https://example.org/tor.xml",
        kind: "web",
        lifecycle: "permanent",
        enabled: 1,
        is_default: 0,
        filters: { include_genres: [], exclude_genres: [] },
      },
    ];
    const baseSettings = {
      embedding_backend: "local",
      embedding_model: "hashing-768",
      embedding_url: "",
      embedding_api_key_set: false,
      librarr_url: "",
      librarr_api_key_set: false,
      librarr_media_type: "audiobook",
      digest: {},
    };
    const sciFiBook = {
      id: 701,
      title: "Orbital Echo",
      author: "A. Author",
      cover_url: "",
      source_url: "https://example.org/orbital-echo",
      source_id: 14,
      source_name: "Tor.com Sci-Fi",
      source_enabled: true,
      quality_status: "accepted",
      release_date: "2025-02-01",
      genres: ["Science Fiction"],
      score: 91,
      metadata_confidence: 0.9,
      description: "Sci-fi pick.",
      explanation: ["Matches your sci-fi reads"],
      status: "recommended",
    };

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string | URL) => {
        const parsed = new URL(typeof input === "string" ? input : input.toString());
        const pathWithQuery = `${parsed.pathname}${parsed.search}`;
        requestedPaths.push(pathWithQuery);
        if (parsed.pathname === "/api/overview") {
          const isDiscover = parsed.searchParams.get("view") === "discover";
          const includeGenres =
            isDiscover ||
            parsed.searchParams.get("include_recommendation_genres") === "true";
          return new Response(
            JSON.stringify({
              hydrated: {
                discover: isDiscover,
                saved: false,
                decisions: false,
                history: false,
              },
              recommendation_run_id: isDiscover ? "run-exclude-1" : "",
              recommendations: isDiscover ? [sciFiBook] : [],
              recommendations_has_more: isDiscover,
              recommendation_genres: includeGenres
                ? ["Fantasy", "Romance", "Science Fiction"]
                : [],
              decisions: [],
              history: [],
              sources: baseSources,
              settings: baseSettings,
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (parsed.pathname === "/api/recommendations") {
          const headers: Record<string, string> = {
            "content-type": "application/json",
            "x-bookward-has-more": "true",
            "x-bookward-recommendation-run": "run-combined-1",
          };
          if (parsed.searchParams.has("similar_to_read")) {
            headers["x-bookward-similar-anchor"] = JSON.stringify({
              entity_type: "read",
              entity_id: 10,
              title: "Dune",
              author: "Frank Herbert",
              cache_status: "cached",
            });
          }
          return new Response(JSON.stringify([sciFiBook]), {
            status: 200,
            headers,
          });
        }
        throw new Error(`Unexpected fetch path: ${pathWithQuery}`);
      }),
    );

    // 1. Exclude-only Discover URL routes through /api/overview?view=sources + /api/recommendations in parallel
    const excludeOnly = (await load({
      url: new URL("http://afterword.test/?exclude_genre=Romance"),
      locals: { user: null },
    } as never)) as {
      books: unknown[];
      recommendation_run_id: string;
      recommendations_has_more: boolean;
      recommendation_genres: string[];
      hydrated: { discover: boolean };
      discover_filtered_slice: {
        exclude_genres: string[];
        length: string;
        published_after: number | null;
        published_before: number | null;
        series_mode: string;
        items: Array<{ id: number; title: string; recommendation_run_id: string }>;
        has_more: boolean;
        recommendation_run_id: string;
      } | null;
      discover_exclude_slice: unknown;
      discover_source_slice: unknown;
      discover_similar_slice: unknown;
    };

    expect(requestedPaths.sort()).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false&include_recommendation_genres=true",
      "/api/recommendations?status=recommended&limit=24&offset=0&exclude_genre=Romance",
    ]);
    expect(excludeOnly.books).toEqual([]);
    expect(excludeOnly.recommendation_run_id).toBe("");
    expect(excludeOnly.recommendations_has_more).toBe(false);
    expect(excludeOnly.recommendation_genres).toEqual([
      "Fantasy",
      "Romance",
      "Science Fiction",
    ]);
    expect(excludeOnly.hydrated.discover).toBe(true);
    expect(excludeOnly.discover_source_slice).toBeNull();
    expect(excludeOnly.discover_similar_slice).toBeNull();
    expect(excludeOnly.discover_exclude_slice).toBeNull();
    expect(excludeOnly.discover_filtered_slice).toMatchObject({
      exclude_genres: ["Romance"],
      length: "",
      published_after: null,
      published_before: null,
      series_mode: "all",
      has_more: true,
      recommendation_run_id: "run-combined-1",
    });
    expect(excludeOnly.discover_filtered_slice?.items[0]).toMatchObject({
      id: 701,
      title: "Orbital Echo",
      recommendation_run_id: "run-combined-1",
    });

    // 2. Combined source + exclude_genre forwards exclude_genre to /api/recommendations
    requestedPaths.length = 0;
    const sourcePlusExclude = (await load({
      url: new URL(
        "http://afterword.test/?source=14&exclude_genre=Romance&exclude_genre=Fantasy",
      ),
      locals: { user: null },
    } as never)) as {
      discover_source_slice: {
        source_id: number;
        exclude_genres: string[];
        items: Array<{ id: number }>;
      } | null;
      discover_exclude_slice: unknown;
      discover_filtered_slice: unknown;
    };

    expect(requestedPaths.sort()).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false&include_recommendation_genres=true",
      "/api/recommendations?status=recommended&source_id=14&limit=24&offset=0&exclude_genre=Romance&exclude_genre=Fantasy",
    ]);
    expect(sourcePlusExclude.discover_exclude_slice).toBeNull();
    expect(sourcePlusExclude.discover_filtered_slice).toBeNull();
    expect(sourcePlusExclude.discover_source_slice).toMatchObject({
      source_id: 14,
      exclude_genres: ["Romance", "Fantasy"],
    });
    expect(sourcePlusExclude.discover_source_slice?.items).toHaveLength(1);

    // 3. Combined similar_to_read + source + exclude_genre forwards exclude_genre to /api/recommendations
    requestedPaths.length = 0;
    const similarPlusExclude = (await load({
      url: new URL(
        "http://afterword.test/?source=14&similar_to_read=10&exclude_genre=Romance",
      ),
      locals: { user: null },
    } as never)) as {
      discover_similar_slice: {
        similar_to_read: number | null;
        source_id: number | null;
        exclude_genres: string[];
        items: Array<{ id: number }>;
      } | null;
      discover_exclude_slice: unknown;
      discover_filtered_slice: unknown;
    };

    expect(requestedPaths.sort()).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false&include_recommendation_genres=true",
      "/api/recommendations?status=recommended&limit=24&offset=0&source_id=14&similar_to_read=10&exclude_genre=Romance",
    ]);
    expect(similarPlusExclude.discover_exclude_slice).toBeNull();
    expect(similarPlusExclude.discover_filtered_slice).toBeNull();
    expect(similarPlusExclude.discover_similar_slice).toMatchObject({
      similar_to_read: 10,
      source_id: 14,
      exclude_genres: ["Romance"],
    });
    expect(similarPlusExclude.discover_similar_slice?.items).toHaveLength(1);
  });

  it("routes length, publication year, series, and combined Discover URL filters through /api/overview?view=sources and /api/recommendations in parallel", async () => {
    const requestedPaths: string[] = [];
    const baseSources = [
      {
        id: 14,
        name: "Tor.com Sci-Fi",
        url: "https://example.org/tor.xml",
        kind: "web",
        lifecycle: "permanent",
        enabled: 1,
        is_default: 0,
        filters: { include_genres: [], exclude_genres: [] },
      },
      {
        id: 19,
        name: "Paused Speculative Feed",
        url: "https://example.org/paused.xml",
        kind: "web",
        lifecycle: "permanent",
        enabled: 0,
        is_default: 0,
        filters: { include_genres: [], exclude_genres: [] },
      },
    ];
    const baseSettings = {
      embedding_backend: "local",
      embedding_model: "hashing-768",
      embedding_url: "",
      embedding_api_key_set: false,
      librarr_url: "",
      librarr_api_key_set: false,
      librarr_media_type: "audiobook",
      digest: {},
    };
    const filteredBook = {
      id: 711,
      title: "Short Standalone Signal",
      author: "A. Author",
      cover_url: "",
      source_url: "https://example.org/signal",
      source_id: 14,
      source_name: "Tor.com Sci-Fi",
      source_enabled: true,
      quality_status: "accepted",
      release_date: "2023-06-15",
      genres: ["Science Fiction"],
      score: 92,
      metadata_confidence: 0.9,
      description: "Compact sci-fi novel.",
      explanation: ["Matches your sci-fi reads"],
      status: "recommended",
    };

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string | URL) => {
        const parsed = new URL(typeof input === "string" ? input : input.toString());
        const pathWithQuery = `${parsed.pathname}${parsed.search}`;
        requestedPaths.push(pathWithQuery);
        if (parsed.pathname === "/api/overview") {
          const isDiscover = parsed.searchParams.get("view") === "discover";
          return new Response(
            JSON.stringify({
              hydrated: {
                discover: isDiscover,
                saved: false,
                decisions: false,
                history: false,
              },
              recommendation_run_id: isDiscover ? "run-unfiltered-1" : "",
              recommendations: isDiscover ? [filteredBook] : [],
              recommendations_has_more: false,
              recommendation_genres: isDiscover ? ["Science Fiction"] : [],
              decisions: [],
              history: [],
              sources: baseSources,
              settings: baseSettings,
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (parsed.pathname === "/api/recommendations") {
          const headers: Record<string, string> = {
            "content-type": "application/json",
            "x-bookward-has-more": "true",
            "x-bookward-recommendation-run": "run-filtered-1",
          };
          if (parsed.searchParams.has("similar_to_candidate")) {
            headers["x-bookward-similar-anchor"] = JSON.stringify({
              entity_type: "candidate",
              entity_id: 42,
              title: "Solaris",
              author: "Stanislaw Lem",
              cache_status: "cached",
            });
          }
          return new Response(JSON.stringify([filteredBook]), {
            status: 200,
            headers,
          });
        }
        throw new Error(`Unexpected fetch path: ${pathWithQuery}`);
      }),
    );

    // 1. Single length filter
    const lengthOnly = (await load({
      url: new URL("http://afterword.test/?length=short"),
      locals: { user: null },
    } as never)) as {
      books: unknown[];
      recommendation_run_id: string;
      hydrated: { discover: boolean };
      discover_filtered_slice: Record<string, unknown> | null;
      discover_source_slice: unknown;
      discover_similar_slice: unknown;
    };
    expect(requestedPaths.sort()).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false&include_recommendation_genres=true",
      "/api/recommendations?status=recommended&limit=24&offset=0&length=short",
    ]);
    expect(lengthOnly.books).toEqual([]);
    expect(lengthOnly.recommendation_run_id).toBe("");
    expect(lengthOnly.hydrated.discover).toBe(true);
    expect(lengthOnly.discover_source_slice).toBeNull();
    expect(lengthOnly.discover_similar_slice).toBeNull();
    expect(lengthOnly.discover_filtered_slice).toMatchObject({
      exclude_genres: [],
      length: "short",
      published_after: null,
      published_before: null,
      series_mode: "all",
      has_more: true,
      recommendation_run_id: "run-filtered-1",
    });

    // 2. Publication year range + series filter
    requestedPaths.length = 0;
    const yearAndSeries = (await load({
      url: new URL(
        "http://afterword.test/?published_after=2020&published_before=2025&series=standalone",
      ),
      locals: { user: null },
    } as never)) as {
      discover_filtered_slice: Record<string, unknown> | null;
    };
    expect(requestedPaths.sort()).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false&include_recommendation_genres=true",
      "/api/recommendations?status=recommended&limit=24&offset=0&published_after=2020&published_before=2025&series_mode=standalone",
    ]);
    expect(yearAndSeries.discover_filtered_slice).toMatchObject({
      exclude_genres: [],
      length: "",
      published_after: 2020,
      published_before: 2025,
      series_mode: "standalone",
    });

    // 3. Combined source + exclude_genre + length + year + series
    requestedPaths.length = 0;
    const sourceCombined = (await load({
      url: new URL(
        "http://afterword.test/?source=14&exclude_genre=Romance&length=medium&published_after=2021&published_before=2024&series=started_series",
      ),
      locals: { user: null },
    } as never)) as {
      discover_source_slice: Record<string, unknown> | null;
      discover_filtered_slice: unknown;
    };
    expect(requestedPaths.sort()).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false&include_recommendation_genres=true",
      "/api/recommendations?status=recommended&source_id=14&limit=24&offset=0&exclude_genre=Romance&length=medium&published_after=2021&published_before=2024&series_mode=started_series",
    ]);
    expect(sourceCombined.discover_filtered_slice).toBeNull();
    expect(sourceCombined.discover_source_slice).toMatchObject({
      source_id: 14,
      exclude_genres: ["Romance"],
      length: "medium",
      published_after: 2021,
      published_before: 2024,
      series_mode: "started_series",
    });

    // 4. Combined similar_to_candidate + source + exclude_genre + length + year + series
    requestedPaths.length = 0;
    const similarCombined = (await load({
      url: new URL(
        "http://afterword.test/?source=14&similar_to_candidate=42&exclude_genre=Romance&length=long&published_before=2023&series=standalone",
      ),
      locals: { user: null },
    } as never)) as {
      discover_similar_slice: Record<string, unknown> | null;
      discover_source_slice: unknown;
      discover_filtered_slice: unknown;
    };
    expect(requestedPaths.sort()).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false&include_recommendation_genres=true",
      "/api/recommendations?status=recommended&limit=24&offset=0&source_id=14&similar_to_candidate=42&exclude_genre=Romance&length=long&published_before=2023&series_mode=standalone",
    ]);
    expect(similarCombined.discover_source_slice).toBeNull();
    expect(similarCombined.discover_filtered_slice).toBeNull();
    expect(similarCombined.discover_similar_slice).toMatchObject({
      similar_to_read: null,
      similar_to_candidate: 42,
      source_id: 14,
      exclude_genres: ["Romance"],
      length: "long",
      published_after: null,
      published_before: 2023,
      series_mode: "standalone",
    });

    // 5. Paused source + length still returns discover_source_notice and drops slices
    requestedPaths.length = 0;
    const pausedSourceWithLength = (await load({
      url: new URL("http://afterword.test/?source=19&length=short"),
      locals: { user: null },
    } as never)) as {
      discover_source_notice: unknown;
      discover_source_slice: unknown;
      discover_filtered_slice: unknown;
    };
    expect(pausedSourceWithLength.discover_source_notice).toEqual({
      reason: "paused",
      source_id: 19,
      label: "Paused Speculative Feed",
    });
    expect(pausedSourceWithLength.discover_source_slice).toBeNull();
    expect(pausedSourceWithLength.discover_filtered_slice).toBeNull();

    // 6. Invalid filter values fall back to unfiltered Discover load
    requestedPaths.length = 0;
    const invalidFilters = (await load({
      url: new URL(
        "http://afterword.test/?length=epic&series=trilogy&published_after=2025&published_before=2020",
      ),
      locals: { user: null },
    } as never)) as {
      recommendation_run_id: string;
      discover_filtered_slice: unknown;
    };
    expect(requestedPaths).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=discover",
    ]);
    expect(invalidFilters.recommendation_run_id).toBe("run-unfiltered-1");
    expect(invalidFilters.discover_filtered_slice).toBeNull();
  });

  it("forwards author_familiarity, release_status, genre, and q to /api/recommendations, serializes them into Discover slices, and requests overview recommendation_genres", async () => {
    const requestedPaths: string[] = [];
    const baseSources = [
      {
        id: 14,
        name: "Tor.com Sci-Fi",
        url: "https://example.org/tor.xml",
        kind: "web",
        lifecycle: "permanent",
        enabled: 1,
        is_default: 0,
        filters: { include_genres: [], exclude_genres: [] },
      },
      {
        id: 19,
        name: "Paused Speculative Feed",
        url: "https://example.org/paused.xml",
        kind: "rss",
        lifecycle: "permanent",
        enabled: 0,
        is_default: 0,
        filters: { include_genres: [], exclude_genres: [] },
      },
    ];
    const baseSettings = {
      goodreads_url: "",
      librar_url: "",
      librar_connected: 0,
      embedding_backend: "local",
      embedding_model: "",
      embedding_url: "",
      embedding_api_key_set: false,
      librarr_url: "",
      librarr_api_key_set: false,
      nyt_api_key_set: false,
      librarr_media_type: "audiobook",
      google_books_api_key_set: false,
      source_sync_interval_hours: 24,
      digest: {},
      llm_rerank: {},
      api_tokens: [],
      muted_authors: [],
      external_link_templates: [],
      saved_filter_presets: [],
      unreadable_secrets: [],
    };
    const filteredBook = {
      id: 901,
      title: "Starlight Citadel",
      author: "New Author",
      cover_url: "",
      source_url: "https://example.org/starlight-citadel",
      description: "Upcoming fantasy debut.",
      explanation: ["Matches your fantasy reads"],
      score: 94,
      status: "recommended",
      source_id: 14,
      genres: ["Fantasy"],
      published_on: "2027-02-01",
    };

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: string | URL) => {
        const parsed = new URL(typeof input === "string" ? input : input.toString());
        const pathWithQuery = `${parsed.pathname}${parsed.search}`;
        requestedPaths.push(pathWithQuery);
        if (parsed.pathname === "/api/overview") {
          const isDiscover = parsed.searchParams.get("view") === "discover";
          const includeGenres =
            isDiscover ||
            parsed.searchParams.get("include_recommendation_genres") === "true";
          return new Response(
            JSON.stringify({
              hydrated: {
                discover: isDiscover,
                saved: false,
                decisions: false,
                history: false,
              },
              recommendation_run_id: isDiscover ? "run-unfiltered-9" : "",
              recommendations: isDiscover ? [filteredBook] : [],
              recommendations_has_more: false,
              recommendation_genres: includeGenres
                ? ["Fantasy", "Mystery", "Romance", "Science Fiction"]
                : [],
              decisions: [],
              history: [],
              sources: baseSources,
              settings: baseSettings,
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (parsed.pathname === "/api/recommendations") {
          const headers: Record<string, string> = {
            "content-type": "application/json",
            "x-bookward-has-more": "true",
            "x-bookward-recommendation-run": "run-unified-1",
          };
          if (parsed.searchParams.has("similar_to_read")) {
            headers["x-bookward-similar-anchor"] = JSON.stringify({
              entity_type: "read",
              entity_id: 10,
              title: "Dune",
              author: "Frank Herbert",
              cache_status: "cached",
            });
          }
          return new Response(JSON.stringify([filteredBook]), {
            status: 200,
            headers,
          });
        }
        throw new Error(`Unexpected fetch path: ${pathWithQuery}`);
      }),
    );

    // 1. Combined genre + q + author_familiarity + release_status -> discover_filtered_slice
    const combinedFiltered = (await load({
      url: new URL(
        "http://afterword.test/?genre=Fantasy&q=starlight&author_familiarity=new_authors&release_status=upcoming",
      ),
      locals: { user: null },
    } as never)) as {
      recommendation_genres: string[];
      hydrated: { discover: boolean };
      discover_filtered_slice: Record<string, unknown> | null;
      discover_source_slice: unknown;
      discover_similar_slice: unknown;
    };
    expect(requestedPaths.sort()).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false&include_recommendation_genres=true",
      "/api/recommendations?status=recommended&limit=24&offset=0&search=starlight&genre=Fantasy&author_familiarity=new_authors&release_status=upcoming",
    ]);
    expect(combinedFiltered.hydrated.discover).toBe(true);
    expect(combinedFiltered.recommendation_genres).toEqual([
      "Fantasy",
      "Mystery",
      "Romance",
      "Science Fiction",
    ]);
    expect(combinedFiltered.discover_source_slice).toBeNull();
    expect(combinedFiltered.discover_similar_slice).toBeNull();
    expect(combinedFiltered.discover_filtered_slice).toMatchObject({
      q: "starlight",
      genre: "Fantasy",
      author_familiarity: "new_authors",
      release_status: "upcoming",
      has_more: true,
      recommendation_run_id: "run-unified-1",
    });

    // 2. Combined source + genre + q + author_familiarity + release_status -> discover_source_slice
    requestedPaths.length = 0;
    const sourceSlice = (await load({
      url: new URL(
        "http://afterword.test/?source=14&genre=Fantasy&q=starlight&author_familiarity=read_authors&release_status=published",
      ),
      locals: { user: null },
    } as never)) as {
      discover_source_slice: Record<string, unknown> | null;
      discover_filtered_slice: unknown;
    };
    expect(requestedPaths.sort()).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false&include_recommendation_genres=true",
      "/api/recommendations?status=recommended&source_id=14&limit=24&offset=0&search=starlight&genre=Fantasy&author_familiarity=read_authors&release_status=published",
    ]);
    expect(sourceSlice.discover_filtered_slice).toBeNull();
    expect(sourceSlice.discover_source_slice).toMatchObject({
      source_id: 14,
      q: "starlight",
      genre: "Fantasy",
      author_familiarity: "read_authors",
      release_status: "published",
    });

    // 3. Combined similar_to_read + source + genre + q + author_familiarity + release_status -> discover_similar_slice
    requestedPaths.length = 0;
    const similarSlice = (await load({
      url: new URL(
        "http://afterword.test/?source=14&similar_to_read=10&genre=Fantasy&q=starlight&author_familiarity=new_authors&release_status=upcoming",
      ),
      locals: { user: null },
    } as never)) as {
      discover_similar_slice: Record<string, unknown> | null;
      discover_source_slice: unknown;
      discover_filtered_slice: unknown;
    };
    expect(requestedPaths.sort()).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false&include_recommendation_genres=true",
      "/api/recommendations?status=recommended&limit=24&offset=0&search=starlight&genre=Fantasy&source_id=14&similar_to_read=10&author_familiarity=new_authors&release_status=upcoming",
    ]);
    expect(similarSlice.discover_source_slice).toBeNull();
    expect(similarSlice.discover_filtered_slice).toBeNull();
    expect(similarSlice.discover_similar_slice).toMatchObject({
      source_id: 14,
      similar_to_read: 10,
      similar_to_candidate: null,
      similar_to_list: null,
      q: "starlight",
      genre: "Fantasy",
      author_familiarity: "new_authors",
      release_status: "upcoming",
    });

    // 3b. similar_to_list -> discover_similar_slice forwards similar_to_list to engine
    requestedPaths.length = 0;
    const similarListSlice = (await load({
      url: new URL("http://afterword.test/?similar_to_list=7&genre=Fantasy"),
      locals: { user: null },
    } as never)) as {
      discover_similar_slice: Record<string, unknown> | null;
      discover_source_slice: unknown;
      discover_filtered_slice: unknown;
    };
    expect(requestedPaths.sort()).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false&include_recommendation_genres=true",
      "/api/recommendations?status=recommended&limit=24&offset=0&genre=Fantasy&similar_to_list=7",
    ]);
    expect(similarListSlice.discover_source_slice).toBeNull();
    expect(similarListSlice.discover_filtered_slice).toBeNull();
    expect(similarListSlice.discover_similar_slice).toMatchObject({
      similar_to_read: null,
      similar_to_candidate: null,
      similar_to_list: 7,
      genre: "Fantasy",
    });

    // 4. Paused source + genre still populates recommendation_genres
    requestedPaths.length = 0;
    const pausedSourceWithGenre = (await load({
      url: new URL("http://afterword.test/?source=19&genre=Fantasy"),
      locals: { user: null },
    } as never)) as {
      recommendation_genres: string[];
      discover_source_notice: unknown;
      discover_source_slice: unknown;
    };
    expect(pausedSourceWithGenre.recommendation_genres).toEqual([
      "Fantasy",
      "Mystery",
      "Romance",
      "Science Fiction",
    ]);
    expect(pausedSourceWithGenre.discover_source_notice).toEqual({
      reason: "paused",
      source_id: 19,
      label: "Paused Speculative Feed",
    });
    expect(pausedSourceWithGenre.discover_source_slice).toBeNull();

    // 5. Discover mood, pace, and mood_strictness URL params hydrate discover_filtered_slice
    requestedPaths.length = 0;
    const moodFiltered = (await load({
      url: new URL(
        "http://afterword.test/?mood=tense&mood=dark&pace=slow&mood_strictness=exact",
      ),
      locals: { user: null },
    } as never)) as {
      discover_filtered_slice: Record<string, unknown> | null;
      discover_source_slice: unknown;
      discover_similar_slice: unknown;
    };
    expect(requestedPaths.sort()).toEqual([
      "/api/overview?recommendation_limit=24&decision_limit=24&view=sources&track_impressions=false&include_recommendation_genres=true",
      "/api/recommendations?status=recommended&limit=24&offset=0&mood=dark&mood=tense&pace=slow&mood_strictness=exact",
    ]);
    expect(moodFiltered.discover_source_slice).toBeNull();
    expect(moodFiltered.discover_similar_slice).toBeNull();
    expect(moodFiltered.discover_filtered_slice).toMatchObject({
      moods: ["dark", "tense"],
      pace: "slow",
      mood_strictness: "exact",
      has_more: true,
      recommendation_run_id: "run-unified-1",
    });
  });
  it("saves and deletes filter presets via /api/settings/filter-presets and returns profile deltas", async () => {
    const engineCalls: Array<{ method: string; body: Record<string, unknown> }> = [];
    const store: Array<{
      id: string;
      name: string;
      view: "discover" | "saved";
      filters: Record<string, unknown>;
    }> = [];

    const fetchMock = vi.fn().mockImplementation(
      async (input: RequestInfo | URL, init?: RequestInit) => {
        const url =
          typeof input === "string"
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url;
        if (url.endsWith("/api/settings/filter-presets") && init?.method === "POST") {
          const body = JSON.parse(String(init.body ?? "{}")) as {
            operation: "add" | "delete";
            id?: string;
            name?: string;
            view?: "discover" | "saved";
            filters?: Record<string, unknown>;
          };
          engineCalls.push({ method: "POST", body });
          if (body.operation === "add") {
            const added = {
              id: "quick-sci-fi",
              name: body.name ?? "",
              view: body.view ?? "saved",
              filters: body.filters ?? {},
            };
            store.push(added);
            return new Response(
              JSON.stringify({
                changed: true,
                preset: added,
                saved_filter_presets: [...store],
              }),
              { status: 200, headers: { "content-type": "application/json" } },
            );
          }
          const idx = store.findIndex((item) => item.id === body.id);
          const [removed] = idx >= 0 ? store.splice(idx, 1) : [null];
          return new Response(
            JSON.stringify({
              changed: Boolean(removed),
              preset: removed,
              saved_filter_presets: [...store],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        throw new Error(`Unexpected fetch: ${url}`);
      },
    );
    vi.stubGlobal("fetch", fetchMock);

    const emptyForm = new FormData();
    emptyForm.set("name", "   ");
    emptyForm.set("view", "saved");
    emptyForm.set("filters", JSON.stringify({ genre: "Sci-Fi" }));
    const emptyRes = (await actions.saveFilterPreset!({
      request: new Request("http://localhost/?/saveFilterPreset", {
        method: "POST",
        body: emptyForm,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(emptyRes.status).toBe(400);
    expect(emptyRes.data.message.toLowerCase()).toContain("name");

    const addForm = new FormData();
    addForm.set("name", "Quick sci-fi");
    addForm.set("view", "saved");
    addForm.set(
      "filters",
      JSON.stringify({
        q: "chambers",
        genre: "Sci-Fi",
        exclude_genres: ["Horror"],
        published_after: 2018,
        published_before: null,
        length: "short",
        series_mode: "standalone",
        source_id: null,
        sort: "oldest_saved",
        owned_only: true,
        book_format: "ebook",
        search_mode: "semantic",
      }),
    );
    const addRes = (await actions.saveFilterPreset!({
      request: new Request("http://localhost/?/saveFilterPreset", {
        method: "POST",
        body: addForm,
      }),
    } as never)) as {
      message: string;
      delta?: {
        profile?: {
          saved_filter_presets?: Array<{
            id: string;
            name: string;
            view: string;
            filters?: Record<string, unknown>;
          }>;
        };
      };
    };
    expect(addRes.message).toBe('Saved view "Quick sci-fi".');
    expect(addRes.delta?.profile?.saved_filter_presets).toHaveLength(1);
    expect(addRes.delta?.profile?.saved_filter_presets?.[0]?.id).toBe(
      "quick-sci-fi",
    );
    expect(engineCalls[0]?.body.filters).toMatchObject({
      owned_only: true,
      book_format: "ebook",
      search_mode: "semantic",
    });

    const discoverForm = new FormData();
    discoverForm.set("name", "Semantic discover");
    discoverForm.set("view", "discover");
    discoverForm.set(
      "filters",
      JSON.stringify({
        q: "cozy space",
        owned_only: true,
        book_format: "audiobook",
        search_mode: "semantic",
      }),
    );
    const discoverRes = (await actions.saveFilterPreset!({
      request: new Request("http://localhost/?/saveFilterPreset", {
        method: "POST",
        body: discoverForm,
      }),
    } as never)) as { message: string };
    expect(discoverRes.message).toBe('Saved view "Semantic discover".');
    expect(engineCalls[1]?.body.filters).toMatchObject({
      q: "cozy space",
      owned_only: false,
      book_format: "",
      search_mode: "semantic",
    });

    const deleteForm = new FormData();
    deleteForm.set("id", "quick-sci-fi");
    const deleteRes = (await actions.deleteFilterPreset!({
      request: new Request("http://localhost/?/deleteFilterPreset", {
        method: "POST",
        body: deleteForm,
      }),
    } as never)) as {
      message: string;
      delta?: { profile?: { saved_filter_presets?: unknown[] } };
    };
    expect(deleteRes.message).toBe('Removed saved view "Quick sci-fi".');
    expect(deleteRes.delta?.profile?.saved_filter_presets).toHaveLength(1);
    expect(engineCalls).toHaveLength(3);
  });

  it("handles updateFilterPreset and Reading History saveFilterPreset actions", async () => {
    const engineCalls: Array<{ url: string; method?: string; body: Record<string, unknown> }> = [];
    const fetchMock = vi.fn(
      async (input: string | URL | Request, init?: RequestInit) => {
        const url =
          typeof input === "string"
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url;
        if (url.endsWith("/api/settings/filter-presets") && init?.method === "POST") {
          const body = JSON.parse(String(init.body ?? "{}")) as {
            operation?: string;
            id?: string;
            name?: string;
            view?: string;
            filters?: Record<string, unknown>;
          };
          engineCalls.push({ url, method: init.method, body });
          const preset = {
            id: body.id ?? "missing-covers",
            name: body.name ?? "Missing covers",
            view: body.view ?? "history",
            filters: body.filters ?? {},
          };
          return new Response(
            JSON.stringify({
              changed: true,
              preset,
              saved_filter_presets: [preset],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        throw new Error(`Unexpected fetch: ${url}`);
      },
    );
    vi.stubGlobal("fetch", fetchMock);

    const historyForm = new FormData();
    historyForm.set("name", "Missing covers");
    historyForm.set("view", "history");
    historyForm.set(
      "filters",
      JSON.stringify({
        owned_only: true,
        missing_metadata: "cover_url",
        rating: "5",
      }),
    );
    const saveRes = (await actions.saveFilterPreset!({
      request: new Request("http://localhost/?/saveFilterPreset", {
        method: "POST",
        body: historyForm,
      }),
    } as never)) as {
      message: string;
      delta?: { profile?: { saved_filter_presets?: Array<{ id: string; view: string }> } };
    };
    expect(saveRes.message).toBe('Saved view "Missing covers".');
    expect(saveRes.delta?.profile?.saved_filter_presets?.[0]?.view).toBe("history");
    expect(engineCalls[0]?.body.operation).toBe("add");
    expect(engineCalls[0]?.body.filters).toMatchObject({
      owned_only: true,
      missing_metadata: "cover_url",
      rating: "5",
    });

    const updateForm = new FormData();
    updateForm.set("id", "missing-covers");
    updateForm.set("name", "Owned cover audit");
    updateForm.set("view", "history");
    updateForm.set(
      "filters",
      JSON.stringify({
        owned_only: true,
        missing_metadata: "page_count",
      }),
    );
    const updateRes = (await actions.updateFilterPreset!({
      request: new Request("http://localhost/?/updateFilterPreset", {
        method: "POST",
        body: updateForm,
      }),
    } as never)) as {
      message: string;
      delta?: { profile?: { saved_filter_presets?: Array<{ id: string; name: string }> } };
    };
    expect(updateRes.message).toBe('Updated saved view "Owned cover audit".');
    expect(updateRes.delta?.profile?.saved_filter_presets?.[0]?.name).toBe(
      "Owned cover audit",
    );
    expect(engineCalls[1]?.body).toMatchObject({
      operation: "update",
      id: "missing-covers",
      name: "Owned cover audit",
      view: "history",
    });

    const missingIdForm = new FormData();
    missingIdForm.set("name", "No ID");
    missingIdForm.set("view", "history");
    const missingIdRes = (await actions.updateFilterPreset!({
      request: new Request("http://localhost/?/updateFilterPreset", {
        method: "POST",
        body: missingIdForm,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(missingIdRes.status).toBe(400);
    expect(missingIdRes.data.message.toLowerCase()).toContain("id");
  });

  it("handles saveReadingGoal form action for save, clear, and 400 validation errors", async () => {
    const engineCalls: Array<{ url: string; method?: string; body: Record<string, unknown> }> = [];
    const fetchMock = vi.fn(
      async (input: string | URL | Request, init?: RequestInit) => {
        const url =
          typeof input === "string"
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url;
        if (url.endsWith("/api/settings/reading-goals") && init?.method === "PUT") {
          const body = JSON.parse(String(init.body ?? "{}")) as {
            year?: string;
            books_target?: number | null;
            pages_target?: number | null;
            clear?: boolean;
          };
          engineCalls.push({ url, method: init.method, body });
          if (body.clear) {
            return new Response(
              JSON.stringify({
                changed: true,
                year: body.year,
                goal: null,
                reading_goals: {},
              }),
              { status: 200, headers: { "content-type": "application/json" } },
            );
          }
          return new Response(
            JSON.stringify({
              changed: true,
              year: body.year,
              goal: {
                books_target: body.books_target ?? null,
                pages_target: body.pages_target ?? null,
              },
              reading_goals: {
                [String(body.year)]: {
                  books_target: body.books_target ?? null,
                  pages_target: body.pages_target ?? null,
                },
              },
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        return new Response("Not Found", { status: 404 });
      },
    );
    vi.stubGlobal("fetch", fetchMock);

    const invalidForm = new FormData();
    invalidForm.set("year", "2026");
    invalidForm.set("books_target", "0");
    const invalidRes = (await actions.saveReadingGoal!({
      request: new Request("http://localhost/?/saveReadingGoal", {
        method: "POST",
        body: invalidForm,
      }),
    } as never)) as { status: number; data: { message: string; readingGoalFormError?: string } };
    expect(invalidRes.status).toBe(400);
    expect(invalidRes.data.readingGoalFormError).toContain("Books target");
    expect(engineCalls).toHaveLength(0);

    const saveForm = new FormData();
    saveForm.set("year", "2026");
    saveForm.set("books_target", "24");
    saveForm.set("pages_target", "8000");
    const saveRes = (await actions.saveReadingGoal!({
      request: new Request("http://localhost/?/saveReadingGoal", {
        method: "POST",
        body: saveForm,
      }),
    } as never)) as {
      message: string;
      delta?: {
        profile?: {
          reading_goals?: Record<string, { books_target: number | null; pages_target: number | null }>;
        };
      };
    };
    expect(saveRes.message).toBe("Saved 2026 reading goal.");
    expect(saveRes.delta?.profile?.reading_goals).toEqual({
      "2026": { books_target: 24, pages_target: 8000 },
    });

    const clearForm = new FormData();
    clearForm.set("year", "2026");
    clearForm.set("clear", "1");
    const clearRes = (await actions.saveReadingGoal!({
      request: new Request("http://localhost/?/saveReadingGoal", {
        method: "POST",
        body: clearForm,
      }),
    } as never)) as {
      message: string;
      delta?: {
        profile?: {
          reading_goals?: Record<string, unknown>;
        };
      };
    };
    expect(clearRes.message).toBe("Cleared 2026 reading goal.");
    expect(clearRes.delta?.profile?.reading_goals).toEqual({});
    expect(engineCalls).toHaveLength(2);
  });

  it("handles followAuthor and unfollowAuthor form actions with undo payload and mutual exclusivity", async () => {
    const engineCalls: Array<{ url: string; body: Record<string, unknown> }> = [];
    const fetchMock = vi.fn(
      async (input: string | URL | Request, init?: RequestInit) => {
        const url =
          typeof input === "string"
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url;
        if (url.endsWith("/api/settings/followed-authors") && init?.method === "POST") {
          const body = JSON.parse(String(init.body ?? "{}")) as { author?: string };
          engineCalls.push({ url, body });
          return new Response(
            JSON.stringify({
              changed: true,
              author: { key: "tamsyn muir", name: "Tamsyn Muir" },
              followed_authors: [{ key: "tamsyn muir", name: "Tamsyn Muir" }],
              muted_authors: [],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        if (
          url.endsWith("/api/settings/followed-authors/unfollow") &&
          init?.method === "POST"
        ) {
          const body = JSON.parse(String(init.body ?? "{}")) as {
            author?: string;
            key?: string;
          };
          engineCalls.push({ url, body });
          return new Response(
            JSON.stringify({
              removed: true,
              unfollowed: { key: "tamsyn muir", name: "Tamsyn Muir" },
              followed_authors: [],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        throw new Error(`Unexpected fetch: ${url}`);
      },
    );
    vi.stubGlobal("fetch", fetchMock);

    const emptyForm = new FormData();
    emptyForm.set("author", "   ");
    const emptyRes = (await actions.followAuthor!({
      request: new Request("http://localhost/?/followAuthor", {
        method: "POST",
        body: emptyForm,
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(emptyRes.status).toBe(400);

    const followForm = new FormData();
    followForm.set("author", "Tamsyn Muir");
    const followRes = (await actions.followAuthor!({
      request: new Request("http://localhost/?/followAuthor", {
        method: "POST",
        body: followForm,
      }),
    } as never)) as {
      message: string;
      undo_followed_author?: { key: string; name: string; action: string };
      delta?: {
        profile?: {
          followed_authors?: Array<{ key: string; name: string }>;
          muted_authors?: Array<{ key: string; name: string }>;
        };
      };
    };
    expect(followRes.message).toContain("Tamsyn Muir");
    expect(followRes.undo_followed_author).toEqual({
      key: "tamsyn muir",
      name: "Tamsyn Muir",
      action: "follow",
    });
    expect(followRes.delta?.profile?.followed_authors).toEqual([
      { key: "tamsyn muir", name: "Tamsyn Muir" },
    ]);
    expect(followRes.delta?.profile?.muted_authors).toEqual([]);

    const unfollowForm = new FormData();
    unfollowForm.set("key", "tamsyn muir");
    unfollowForm.set("author", "Tamsyn Muir");
    const unfollowRes = (await actions.unfollowAuthor!({
      request: new Request("http://localhost/?/unfollowAuthor", {
        method: "POST",
        body: unfollowForm,
      }),
    } as never)) as {
      message: string;
      undo_followed_author?: { key: string; name: string; action: string };
      delta?: {
        profile?: {
          followed_authors?: Array<{ key: string; name: string }>;
        };
      };
    };
    expect(unfollowRes.message).toContain("Unfollowed Tamsyn Muir");
    expect(unfollowRes.undo_followed_author).toEqual({
      key: "tamsyn muir",
      name: "Tamsyn Muir",
      action: "unfollow",
    });
    expect(unfollowRes.delta?.profile?.followed_authors).toEqual([]);
    expect(engineCalls).toHaveLength(2);
  });

  it("omits undo payload and reconciles followed_authors when unfollowAuthor is a server no-op", async () => {
    const fetchMock = vi.fn(
      async (input: string | URL | Request, init?: RequestInit) => {
        const url =
          typeof input === "string"
            ? input
            : input instanceof URL
              ? input.toString()
              : input.url;
        if (
          url.endsWith("/api/settings/followed-authors/unfollow") &&
          init?.method === "POST"
        ) {
          return new Response(
            JSON.stringify({
              removed: false,
              unfollowed: null,
              followed_authors: [{ key: "bob jones", name: "Bob Jones" }],
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        throw new Error(`Unexpected fetch: ${url}`);
      },
    );
    vi.stubGlobal("fetch", fetchMock);

    const form = new FormData();
    form.set("key", "alice smith");
    form.set("name", "Alice Smith");
    const res = (await actions.unfollowAuthor!({
      request: new Request("http://localhost/?/unfollowAuthor", {
        method: "POST",
        body: form,
      }),
    } as never)) as {
      message: string;
      undo_followed_author?: { key: string; name: string; action: string };
      undo_label?: string;
      delta?: {
        profile?: {
          followed_authors?: Array<{ key: string; name: string }>;
        };
      };
    };

    expect(res.message).toBe("Alice Smith was not followed.");
    expect(res.undo_followed_author).toBeUndefined();
    expect(res.undo_label).toBeUndefined();
    expect(res.delta?.profile?.followed_authors).toEqual([
      { key: "bob jones", name: "Bob Jones" },
    ]);
  });

  it("gives configureLlmRerank and testLlmRerank a 60-second proxy budget and forwards request.signal", async () => {
    vi.useFakeTimers();
    const timeoutSpy = vi.spyOn(AbortSignal, "timeout");
    try {
      const fetchMock = vi
        .fn()
        .mockImplementationOnce(
          (_url: string, init?: RequestInit) =>
            new Promise<Response>((resolve, reject) => {
              init?.signal?.addEventListener("abort", () => reject(init.signal?.reason), {
                once: true,
              });
              setTimeout(() => {
                resolve(
                  new Response(
                    JSON.stringify({
                      saved: true,
                      checked: true,
                      llm_rerank: {
                        enabled: true,
                        mode: "openai-compatible",
                        provider: "openai-compatible",
                        api_url: "http://llamacpp:8080/v1",
                        model: "llama3.2",
                        api_key_set: false,
                        last_status: "succeeded",
                      },
                    }),
                    {
                      status: 200,
                      headers: { "content-type": "application/json" },
                    },
                  ),
                );
              }, 35_000);
            }),
        )
        .mockImplementationOnce(
          (_url: string, init?: RequestInit) =>
            new Promise<Response>((resolve, reject) => {
              init?.signal?.addEventListener("abort", () => reject(init.signal?.reason), {
                once: true,
              });
              setTimeout(() => {
                resolve(
                  new Response(
                    JSON.stringify({
                      ok: true,
                      model: "llama3.2",
                    }),
                    {
                      status: 200,
                      headers: { "content-type": "application/json" },
                    },
                  ),
                );
              }, 35_000);
            }),
        )
        .mockImplementationOnce(
          (_url: string, init?: RequestInit) =>
            new Promise<Response>((_resolve, reject) => {
              init?.signal?.addEventListener("abort", () => reject(init.signal?.reason), {
                once: true,
              });
            }),
        )
        .mockImplementationOnce(
          (_url: string, init?: RequestInit) =>
            new Promise<Response>((_resolve, reject) => {
              init?.signal?.addEventListener("abort", () => reject(init.signal?.reason), {
                once: true,
              });
            }),
        );
      vi.stubGlobal("fetch", fetchMock);

      const configureForm = new FormData();
      configureForm.set("enabled", "on");
      configureForm.set("mode", "openai-compatible");
      configureForm.set("apiUrl", "http://llamacpp:8080/v1");
      configureForm.set("model", "llama3.2");

      const pendingConfigure = actions.configureLlmRerank!({
        request: new Request("http://afterword.test/?/configureLlmRerank", {
          method: "POST",
          body: configureForm,
        }),
      } as never);
      await vi.advanceTimersByTimeAsync(35_000);
      const configureResult = (await pendingConfigure) as { message: string };
      expect(configureResult.message).toBe("LLM reranker settings saved and verified.");
      expect(timeoutSpy).toHaveBeenNthCalledWith(1, 60_000);

      const testForm = new FormData();
      testForm.set("mode", "openai-compatible");
      testForm.set("apiUrl", "http://llamacpp:8080/v1");
      testForm.set("model", "llama3.2");

      const pendingTest = actions.testLlmRerank!({
        request: new Request("http://afterword.test/?/testLlmRerank", {
          method: "POST",
          body: testForm,
        }),
      } as never);
      await vi.advanceTimersByTimeAsync(35_000);
      const testResult = (await pendingTest) as { message: string };
      expect(testResult.message).toBe("LLM connection verified (llama3.2).");
      expect(timeoutSpy).toHaveBeenNthCalledWith(2, 60_000);

      // Forwarded request.signal aborts outbound fetch immediately without marking the engine unavailable.
      const { currentEngineVerification, withRequestContext } = await import(
        "#lib/server/request-context.js"
      );

      await withRequestContext({}, async () => {
        const configureAbort = new AbortController();
        const configureAbortForm = new FormData();
        configureAbortForm.set("enabled", "on");
        configureAbortForm.set("mode", "openai-compatible");
        configureAbortForm.set("apiUrl", "http://llamacpp:8080/v1");
        configureAbortForm.set("model", "llama3.2");
        const configureAbortRequest = new Request(
          "http://afterword.test/?/configureLlmRerank",
          {
            method: "POST",
            body: configureAbortForm,
            signal: configureAbort.signal,
          },
        );
        const pendingAbortedConfigure = actions.configureLlmRerank!({
          request: configureAbortRequest,
        } as never);
        await vi.advanceTimersByTimeAsync(1_000);
        configureAbort.abort(new DOMException("Client disconnected", "AbortError"));
        const abortedConfigure = (await pendingAbortedConfigure) as {
          status: number;
          data: { message: string };
        };
        expect(currentEngineVerification()).not.toBe("unavailable");
        expect(abortedConfigure.data.message).not.toBe(
          "Bookward's recommendation engine is unavailable.",
        );
        expect(
          (fetchMock.mock.calls[2]?.[1] as RequestInit | undefined)?.signal?.aborted,
        ).toBe(true);
      });

      await withRequestContext({}, async () => {
        const testAbort = new AbortController();
        const testAbortForm = new FormData();
        testAbortForm.set("mode", "openai-compatible");
        testAbortForm.set("apiUrl", "http://llamacpp:8080/v1");
        testAbortForm.set("model", "llama3.2");
        const testAbortRequest = new Request("http://afterword.test/?/testLlmRerank", {
          method: "POST",
          body: testAbortForm,
          signal: testAbort.signal,
        });
        const pendingAbortedTest = actions.testLlmRerank!({
          request: testAbortRequest,
        } as never);
        await vi.advanceTimersByTimeAsync(1_000);
        testAbort.abort(new DOMException("Client disconnected", "AbortError"));
        const abortedTest = (await pendingAbortedTest) as {
          status: number;
          data: { message: string };
        };
        expect(currentEngineVerification()).not.toBe("unavailable");
        expect(abortedTest.data.message).not.toBe(
          "Bookward's recommendation engine is unavailable.",
        );
        expect(
          (fetchMock.mock.calls[3]?.[1] as RequestInit | undefined)?.signal?.aborted,
        ).toBe(true);
      });
    } finally {
      timeoutSpy.mockRestore();
      vi.useRealTimers();
    }
  });

  it("loads initialBookCheckSearch for check_q and check_isbn deep links, handling precedence, validation, empty values, and engine errors", async () => {
    const minimalOverview = {
      recommendations: [],
      decisions: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };
    const sampleMatch = {
      title: "Dune",
      author: "Frank Herbert",
      description: "A desert planet epic.",
      cover_url: "https://covers.example/dune.jpg",
      genres: ["Science Fiction"],
      release_date: "1965-08-01",
      publish_year: 1965,
      isbn13: "9780441172719",
      isbn10: "0441172717",
      provider: "openlibrary",
      provider_id: "OL893415W",
      library_status: null,
      library_rating: null,
      candidate_id: null,
    };

    // 1. Valid check_q without explicit view=sources opens sources and runs search
    const fetchCheckQ = vi.fn().mockImplementation((input: string | URL) => {
      const target = String(input);
      if (target.includes("/api/check-book/search")) {
        return new Response(
          JSON.stringify({ query: "Dune", results: [sampleMatch] }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(JSON.stringify(minimalOverview), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchCheckQ);

    const checkQResult = (await load({
      url: new URL("http://afterword.test/?check_q=Dune"),
      locals: { user: null },
    } as never)) as {
      initialBookCheckSearch: {
        query: string;
        results: Array<{ title: string }>;
        attempted: boolean;
        error: string | null;
      } | null;
    };
    expect(checkQResult.initialBookCheckSearch).toEqual({
      query: "Dune",
      results: [sampleMatch],
      attempted: true,
      error: null,
    });
    expect(
      fetchCheckQ.mock.calls.some(([u]) =>
        String(u).includes("/api/check-book/search?q=Dune&limit=5"),
      ),
    ).toBe(true);
    // Because check_q resolves explicitView to "sources", overview uses view=sources
    expect(
      fetchCheckQ.mock.calls.some(([u]) => {
        const parsed = new URL(String(u));
        return (
          parsed.pathname.endsWith("/api/overview") &&
          parsed.searchParams.get("view") === "sources"
        );
      }),
    ).toBe(true);

    // 2. Valid check_isbn takes precedence over check_q and normalizes ISBN-10 to ISBN-13
    const fetchCheckIsbn = vi.fn().mockImplementation((input: string | URL) => {
      const target = String(input);
      if (target.includes("/api/check-book/search")) {
        return new Response(
          JSON.stringify({ query: "9780441172719", results: [sampleMatch] }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(JSON.stringify(minimalOverview), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchCheckIsbn);

    const checkIsbnResult = (await load({
      url: new URL(
        "http://afterword.test/?view=sources&check_isbn=0441172717&check_q=Ignored+Title",
      ),
      locals: { user: null },
    } as never)) as {
      initialBookCheckSearch: {
        query: string;
        results: Array<{ title: string }>;
        attempted: boolean;
        error: string | null;
      } | null;
    };
    expect(checkIsbnResult.initialBookCheckSearch).toEqual({
      query: "9780441172719",
      results: [sampleMatch],
      attempted: true,
      error: null,
    });
    expect(
      fetchCheckIsbn.mock.calls.some(([u]) =>
        String(u).includes("/api/check-book/search?q=9780441172719&limit=5"),
      ),
    ).toBe(true);

    // 3. Invalid ISBN checksum returns inline validation error without calling search endpoint
    const fetchInvalidIsbn = vi.fn().mockImplementation(
      () =>
        new Response(JSON.stringify(minimalOverview), {
          status: 200,
          headers: { "content-type": "application/json" },
        }),
    );
    vi.stubGlobal("fetch", fetchInvalidIsbn);

    const invalidIsbnResult = (await load({
      url: new URL("http://afterword.test/?check_isbn=9780441172710"),
      locals: { user: null },
    } as never)) as {
      initialBookCheckSearch: {
        query: string;
        results: unknown[];
        attempted: boolean;
        error: string | null;
      } | null;
    };
    expect(invalidIsbnResult.initialBookCheckSearch).toEqual({
      query: "9780441172710",
      results: [],
      attempted: false,
      error: "Enter a valid 10-digit or 13-digit ISBN with a valid checksum.",
    });
    expect(
      fetchInvalidIsbn.mock.calls.some(([u]) =>
        String(u).includes("/api/check-book/search"),
      ),
    ).toBe(false);

    // 4. Empty values do not trigger search or error
    const emptyResult = (await load({
      url: new URL("http://afterword.test/?view=sources&check_q=%20%20&check_isbn="),
      locals: { user: null },
    } as never)) as { initialBookCheckSearch: unknown };
    expect(emptyResult.initialBookCheckSearch).toBeNull();

    // 5. Upstream engine search failure returns inline error instead of failing route load
    const fetchEngineError = vi.fn().mockImplementation((input: string | URL) => {
      const target = String(input);
      if (target.includes("/api/check-book/search")) {
        return new Response(
          JSON.stringify({ detail: "Catalog search provider temporarily unavailable." }),
          { status: 502, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(JSON.stringify(minimalOverview), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchEngineError);

    const errorResult = (await load({
      url: new URL("http://afterword.test/?view=sources&check_q=Piranesi"),
      locals: { user: null },
    } as never)) as {
      initialBookCheckSearch: {
        query: string;
        results: unknown[];
        attempted: boolean;
        error: string | null;
      } | null;
    };
    expect(errorResult.initialBookCheckSearch).toEqual({
      query: "Piranesi",
      results: [],
      attempted: false,
      error: "Bookward's recommendation engine is unavailable.",
    });
  });

  it("loads Discover multi-book and contrastive similarity slice on SSR", async () => {
    const overview = {
      recommendations: [],
      decisions: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
      },
    };
    const blendAnchor = {
      entity_type: "blend",
      entity_id: 11,
      title: "Piranesi + 1 more",
      author: "",
      cache_status: "cached",
      positive_anchors: [
        { entity_type: "read", entity_id: 11, title: "Piranesi", author: "Susanna Clarke", cache_status: "cached" },
        { entity_type: "candidate", entity_id: 22, title: "The Starless Sea", author: "Erin Morgenstern", cache_status: "cached" },
      ],
      negative_anchors: [
        { entity_type: "candidate", entity_id: 33, title: "Grimdark Siege", author: "Author X", cache_status: "cached" },
      ],
    };
    let capturedRecUrl = "";
    const fetchMock = vi.fn().mockImplementation((input: string | URL) => {
      const target = String(input);
      if (target.includes("/api/recommendations")) {
        capturedRecUrl = target;
        return new Response(
          JSON.stringify([
            {
              id: 44,
              title: "The Night Circus",
              author: "Erin Morgenstern",
              description: "A magical competition.",
              cover_url: "",
              source_url: "",
              release_date: "2011-09-13",
              date_kind: "published",
              genres: ["Fantasy"],
              score: 91,
              explanation: ["Blend match"],
              status: "recommended",
              source_name: "Test Source",
            },
          ]),
          {
            status: 200,
            headers: {
              "content-type": "application/json",
              "X-Bookward-Has-More": "false",
              "X-Bookward-Similar-Anchor": JSON.stringify(blendAnchor),
            },
          },
        );
      }
      return new Response(JSON.stringify(overview), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = (await load({
      url: new URL(
        "http://afterword.test/?similar_to_read=11&similar_to_candidate=22&not_similar_to_candidate=33",
      ),
      locals: { user: null },
    } as never)) as {
      discover_similar_slice: {
        similar_to_reads: number[];
        similar_to_candidates: number[];
        not_similar_to_reads: number[];
        not_similar_to_candidates: number[];
        similar_anchor: typeof blendAnchor;
        items: Array<{ id: number }>;
      } | null;
    };

    expect(capturedRecUrl).toContain("similar_to_read=11");
    expect(capturedRecUrl).toContain("similar_to_candidate=22");
    expect(capturedRecUrl).toContain("not_similar_to_candidate=33");
    expect(result.discover_similar_slice?.similar_to_reads).toEqual([11]);
    expect(result.discover_similar_slice?.similar_to_candidates).toEqual([22]);
    expect(result.discover_similar_slice?.not_similar_to_reads).toBeUndefined();
    expect(result.discover_similar_slice?.not_similar_to_candidates).toEqual([33]);
    expect(result.discover_similar_slice?.similar_anchor).toEqual(blendAnchor);
    expect(result.discover_similar_slice?.items.map((item) => item.id)).toEqual([44]);
  });

  it("normalizes llm_scoring in load and fallback, computes card statuses, and handles retryLlmScoring", async () => {
    const { llmScoringCardStatus } = await import("#lib/llm-rerank-ui.js");

    expect(
      llmScoringCardStatus({ enabled: false, last_status: "failed", last_error: "HTTP 401" }),
    ).toMatchObject({
      state: "disabled",
      label: "Disabled",
      badgeClass: "preset-tonal-surface",
      alert: false,
    });
    expect(
      llmScoringCardStatus({ enabled: true, last_status: "succeeded", last_error: "" }),
    ).toMatchObject({
      state: "active",
      label: "Active",
      badgeClass: "preset-tonal-success",
      alert: false,
    });
    expect(
      llmScoringCardStatus({
        enabled: true,
        last_status: "retry_scheduled",
        last_error: "HTTP 429",
      }),
    ).toMatchObject({
      state: "retry_scheduled",
      label: "Retry scheduled",
      badgeClass: "preset-tonal-warning",
      alert: true,
    });
    expect(
      llmScoringCardStatus({
        enabled: true,
        last_status: "monthly_budget_reached",
        last_error: "HTTP 429",
      }),
    ).toMatchObject({
      state: "budget_paused",
      label: "Budget paused",
      badgeClass: "preset-tonal-warning",
      alert: true,
    });
    expect(
      llmScoringCardStatus({
        enabled: true,
        last_status: "failed",
        last_error: "HTTP 401",
      }),
    ).toMatchObject({
      state: "failed",
      label: "Failed",
      badgeClass: "preset-tonal-error",
      alert: true,
    });

    const overview = {
      recommendations: [],
      history: [],
      sources: [],
      settings: {
        embedding_backend: "local",
        embedding_model: "hashing-768",
        embedding_url: "",
        embedding_api_key_set: false,
        librarr_url: "",
        librarr_api_key_set: false,
        librarr_media_type: "audiobook",
        digest: {},
        llm_scoring: {
          enabled: true,
          model: "claude-sonnet-5-6",
          api_key_set: true,
          monthly_budget_usd: 10,
          month_spend_usd: 1.42,
          last_status: "failed",
          last_error: "LLM scoring request failed: HTTP 401",
          last_attempt_at: "2026-12-29T10:15:00+00:00",
          last_success_at: "2026-12-28T18:10:00+00:00",
          retry_count: 0,
          max_retries: 3,
          next_retry_at: "",
          hold_until: "2026-12-29T14:15:00+00:00",
        },
      },
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes("/api/settings/llm-scoring/retry")) {
          return new Response(
            JSON.stringify({
              job_id: "12345678-aaaa-bbbb-cccc-1234567890ab",
              queued: true,
              skipped: null,
              llm_scoring: {
                enabled: true,
                model: "claude-sonnet-5-6",
                api_key_set: true,
                monthly_budget_usd: 10,
                month_spend_usd: 1.42,
                last_status: "",
                last_error: "",
                last_attempt_at: "2026-12-29T10:15:00+00:00",
                last_success_at: "2026-12-28T18:10:00+00:00",
                retry_count: 0,
                max_retries: 3,
                next_retry_at: "",
                hold_until: "",
              },
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        return new Response(JSON.stringify(overview), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }),
    );

    const loaded = (await load({
      url: new URL("http://afterword.test/?view=settings"),
      locals: { user: null },
    } as never)) as {
      profile: {
        llm_scoring: {
          enabled: boolean;
          model: string;
          month_spend_usd: number;
          monthly_budget_usd: number;
          hold_until: string;
        };
      };
    };
    expect(loaded.profile.llm_scoring).toMatchObject({
      enabled: true,
      model: "claude-sonnet-5-6",
      api_key_set: true,
      monthly_budget_usd: 10,
      month_spend_usd: 1.42,
      last_status: "failed",
      last_error: "LLM scoring request failed: HTTP 401",
      hold_until: "2026-12-29T14:15:00+00:00",
    });

    const retryResult = (await actions.retryLlmScoring!({
      request: new Request("http://afterword.test/?/retryLlmScoring", {
        method: "POST",
      }),
    } as never)) as {
      message: string;
      delta?: { profile?: { llm_scoring?: Record<string, unknown> } };
    };
    expect(retryResult.message).toBe("Claude LLM scoring retry queued (12345678).");
    expect(retryResult.delta?.profile?.llm_scoring).toMatchObject({
      enabled: true,
      last_status: "",
      last_error: "",
      hold_until: "",
    });

    // Verify skipped statuses and error handling.
    const skippedCases = [
      {
        payload: { job_id: "existing-job", queued: false, skipped: "already_running" },
        expected: "Claude LLM scoring is already queued or running.",
      },
      {
        payload: { job_id: null, queued: false, skipped: "monthly_budget_reached" },
        expected: "Claude LLM scoring is paused because the monthly budget has been reached.",
      },
      {
        payload: { job_id: null, queued: false, skipped: "nothing_pending" },
        expected: "Claude scoring hold cleared. No books currently need scoring.",
      },
    ];
    for (const testCase of skippedCases) {
      vi.stubGlobal(
        "fetch",
        vi.fn(async () =>
          new Response(JSON.stringify(testCase.payload), {
            status: 200,
            headers: { "content-type": "application/json" },
          }),
        ),
      );
      const outcome = (await actions.retryLlmScoring!({
        request: new Request("http://afterword.test/?/retryLlmScoring", {
          method: "POST",
        }),
      } as never)) as { message: string };
      expect(outcome.message).toBe(testCase.expected);
    }

    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        new Response(
          JSON.stringify({ detail: "Claude LLM scoring is not configured on the server" }),
          { status: 400, headers: { "content-type": "application/json" } },
        ),
      ),
    );
    const failedOutcome = (await actions.retryLlmScoring!({
      request: new Request("http://afterword.test/?/retryLlmScoring", {
        method: "POST",
      }),
    } as never)) as { status: number; data: { message: string } };
    expect(failedOutcome.status).toBe(400);
    expect(failedOutcome.data.message).toContain("not configured");

    // Verify fallback profile defaults when engine returns a restore-fenced 503 on load.
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).includes("/api/overview")) {
          return new Response(
            JSON.stringify({
              detail:
                "Profile database is unavailable because an interrupted restore has not been recovered. Restore a valid backup or ask an administrator to clear the restore journal.",
            }),
            { status: 503, headers: { "content-type": "application/json" } },
          );
        }
        return new Response(JSON.stringify({ backups: [] }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }),
    );
    const fallbackLoaded = (await load({
      url: new URL("http://afterword.test/?view=settings"),
      locals: { user: null },
    } as never)) as {
      profile: { llm_scoring: Record<string, unknown> };
    };
    expect(fallbackLoaded.profile.llm_scoring).toEqual({
      enabled: false,
      model: "",
      api_key_set: false,
      monthly_budget_usd: 0,
      month_spend_usd: 0,
      last_status: "",
      last_error: "",
      last_attempt_at: "",
      last_success_at: "",
      retry_count: 0,
      max_retries: 3,
      next_retry_at: "",
      hold_until: "",
    });
  });
});
