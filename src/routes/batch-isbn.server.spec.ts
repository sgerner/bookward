import { afterEach, describe, expect, it, vi } from "vitest";
import { actions } from "./+page.server";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function formRequest(actionName: string, fields: Record<string, string>) {
  const body = new URLSearchParams(fields);
  return new Request(`http://localhost/?/${actionName}`, {
    method: "POST",
    headers: { "content-type": "application/x-www-form-urlencoded" },
    body,
  });
}

describe("batch ISBN server actions", () => {
  it("resolveBatchIsbn rejects invalid checksum ISBNs with 400", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const result = (await actions.resolveBatchIsbn({
      request: formRequest("resolveBatchIsbn", { isbn: "9780441172710" }),
    } as never)) as { status: number; data: { message: string } };

    expect(result.status).toBe(400);
    expect(result.data.message).toMatch(/valid checksum/i);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("resolveBatchIsbn queries /api/check-book/search and posts the matching edition to /api/check-book", async () => {
    const calls: Array<{ url: string; method: string; body?: unknown }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      const parsedBody =
        typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
      calls.push({ url, method, body: parsedBody });

      if (url.includes("/api/check-book/search")) {
        return new Response(
          JSON.stringify({
            query: "9780441172719",
            results: [
              {
                title: "Dune",
                author: "Frank Herbert",
                description: "Desert planet politics.",
                cover_url: "https://covers.openlibrary.org/b/isbn/9780441172719-M.jpg",
                genres: ["Science Fiction"],
                release_date: "1965",
                date_kind: "year",
                publish_year: 1965,
                isbn13: "9780441172719",
                isbn10: "0441172717",
                provider: "openlibrary",
                provider_id: "OL123M",
                library_status: "read",
                library_rating: 5,
                candidate_id: 42,
              },
            ],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }

      if (url.endsWith("/api/check-book") && method === "POST") {
        return new Response(
          JSON.stringify({
            candidate_id: 42,
            title: "Dune",
            author: "Frank Herbert",
            cover_url: "https://covers.openlibrary.org/b/isbn/9780441172719-M.jpg",
            release_date: "1965",
            date_kind: "year",
            isbn13: "9780441172719",
            isbn10: "0441172717",
            score: 91,
            verdict: "Strong match",
            library_status: "read",
            library_rating: 5,
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }

      return new Response("Not found", { status: 404 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = (await actions.resolveBatchIsbn({
      request: formRequest("resolveBatchIsbn", { isbn: "0-441-17271-7" }),
    } as never)) as {
      batchIsbnResolved: {
        isbn: string;
        candidate_id: number;
        title: string;
        author: string;
        library_status: string | null;
      };
    };

    expect(calls).toHaveLength(2);
    expect(calls[0]?.url).toContain("/api/check-book/search?q=9780441172719");
    expect(calls[1]?.url).toContain("/api/check-book");
    expect(result.batchIsbnResolved).toMatchObject({
      isbn: "9780441172719",
      candidate_id: 42,
      title: "Dune",
      author: "Frank Herbert",
      library_status: "read",
    });
  });

  it("commitBatchIsbn shortlists active books via bulk-feedback, applies metadata and tags, and skips flagged items", async () => {
    const calls: Array<{ url: string; method: string; body?: unknown }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      const parsedBody =
        typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
      calls.push({ url, method, body: parsedBody });

      if (url.endsWith("/api/recommendations/bulk-feedback")) {
        return new Response(
          JSON.stringify({ updated: 2, positions: [{ id: 101, shortlist_position: 1 }] }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      if (url.includes("/metadata") || url.includes("/tags")) {
        return new Response(JSON.stringify({ ok: true }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response("Unexpected", { status: 500 });
    });
    vi.stubGlobal("fetch", fetchMock);

    const payload = {
      destination: "shortlist",
      defaults: {
        owned: true,
        book_format: "print",
        shelf_location: "Study > Shelf 1",
        acquisition_source: "Powell's",
        tags: ["sci-fi", "signed"],
      },
      items: [
        { isbn: "9780441172719", candidate_id: 101, skip: false },
        { isbn: "9791032305690", candidate_id: 102, skip: false },
        { isbn: "9780316769488", candidate_id: 103, skip: true },
      ],
    };

    const result = (await actions.commitBatchIsbn({
      request: formRequest("commitBatchIsbn", { payload: JSON.stringify(payload) }),
    } as never)) as {
      reloadWorkspace: boolean;
      batchIsbnCommit: {
        addedCount: number;
        skippedCount: number;
        failedCount: number;
        results: Array<{ isbn: string; status: string }>;
      };
    };

    expect(result.reloadWorkspace).toBe(true);
    expect(result.batchIsbnCommit.addedCount).toBe(2);
    expect(result.batchIsbnCommit.skippedCount).toBe(1);
    expect(result.batchIsbnCommit.failedCount).toBe(0);

    expect(calls.map((c) => `${c.method} ${new URL(c.url).pathname}`)).toEqual([
      "PUT /api/recommendations/101/metadata",
      "PUT /api/recommendations/101/tags",
      "PUT /api/recommendations/102/metadata",
      "PUT /api/recommendations/102/tags",
      "POST /api/recommendations/bulk-feedback",
    ]);
    expect(calls[calls.length - 1]).toMatchObject({
      method: "POST",
      body: { ids: [101, 102], action: "save" },
    });
    expect(
      calls.find((c) => c.url.endsWith("/api/recommendations/101/tags")),
    ).toMatchObject({
      method: "PUT",
      body: { tags: ["sci-fi", "signed"], merge: true },
    });
    expect(calls.some((c) => c.url.includes("/103/"))).toBe(false);
  });

  it("commitBatchIsbn omits owned when false, skips metadata PUT when no metadata fields are set, and requests merge mode for tags", async () => {
    const calls: Array<{ url: string; method: string; body?: unknown }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      const parsedBody =
        typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
      calls.push({ url, method, body: parsedBody });

      if (url.endsWith("/api/recommendations/bulk-feedback")) {
        return new Response(
          JSON.stringify({ updated: 1, positions: [{ id: 101, shortlist_position: 1 }] }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    // Case 1: owned=false and no other metadata -> skip metadata PUT, still merge tags
    await actions.commitBatchIsbn({
      request: formRequest("commitBatchIsbn", {
        payload: JSON.stringify({
          destination: "shortlist",
          defaults: {
            owned: false,
            book_format: "",
            shelf_location: "",
            acquisition_source: "",
            tags: ["batch-tag"],
          },
          items: [{ isbn: "9780441172719", candidate_id: 101, skip: false }],
        }),
      }),
    } as never);

    expect(calls.map((c) => `${c.method} ${new URL(c.url).pathname}`)).toEqual([
      "PUT /api/recommendations/101/tags",
      "POST /api/recommendations/bulk-feedback",
    ]);
    expect(calls[0]?.body).toEqual({ tags: ["batch-tag"], merge: true });

    // Case 2: owned=false with other metadata -> metadata PUT omits owned
    calls.length = 0;
    await actions.commitBatchIsbn({
      request: formRequest("commitBatchIsbn", {
        payload: JSON.stringify({
          destination: "shortlist",
          defaults: {
            owned: false,
            book_format: "ebook",
            shelf_location: "Kindle",
            acquisition_source: "",
            tags: [],
          },
          items: [{ isbn: "9780441172719", candidate_id: 101, skip: false }],
        }),
      }),
    } as never);

    expect(calls.map((c) => `${c.method} ${new URL(c.url).pathname}`)).toEqual([
      "PUT /api/recommendations/101/metadata",
      "POST /api/recommendations/bulk-feedback",
    ]);
    expect(calls[0]?.body).toEqual({
      book_format: "ebook",
      shelf_location: "Kindle",
    });
    expect("owned" in (calls[0]?.body as Record<string, unknown>)).toBe(false);
  });

  it("commitBatchIsbn excludes Shortlist items whose default updates fail from bulk-feedback", async () => {
    const calls: Array<{ url: string; method: string; body?: unknown }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      const parsedBody =
        typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
      calls.push({ url, method, body: parsedBody });

      if (url.endsWith("/api/recommendations/102/tags")) {
        return new Response(
          JSON.stringify({ detail: "Use 20 personal tags or fewer per book." }),
          { status: 400, headers: { "content-type": "application/json" } },
        );
      }
      if (url.endsWith("/api/recommendations/bulk-feedback")) {
        return new Response(
          JSON.stringify({ updated: 1, positions: [{ id: 101, shortlist_position: 1 }] }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = (await actions.commitBatchIsbn({
      request: formRequest("commitBatchIsbn", {
        payload: JSON.stringify({
          destination: "shortlist",
          defaults: {
            owned: true,
            book_format: "print",
            shelf_location: "",
            acquisition_source: "",
            tags: ["overflow-tag"],
          },
          items: [
            { isbn: "9780441172719", candidate_id: 101, skip: false },
            { isbn: "9791032305690", candidate_id: 102, skip: false },
          ],
        }),
      }),
    } as never)) as {
      delta?: { books?: Array<{ id: number; status: string }> };
      batchIsbnCommit: {
        addedCount: number;
        failedCount: number;
        results: Array<{ isbn: string; candidate_id: number; status: string; message: string }>;
      };
    };

    const bulkCall = calls.find((c) => c.url.endsWith("/api/recommendations/bulk-feedback"));
    expect(bulkCall?.body).toEqual({ ids: [101], action: "save" });
    expect(result.delta?.books).toEqual([{ id: 101, status: "saved" }]);
    expect(result.batchIsbnCommit.addedCount).toBe(1);
    expect(result.batchIsbnCommit.failedCount).toBe(1);
    expect(result.batchIsbnCommit.results).toEqual([
      expect.objectContaining({
        isbn: "9791032305690",
        candidate_id: 102,
        status: "failed",
        message: expect.stringContaining(
          "Use 20 personal tags or fewer per book. Metadata or tags may have been partially saved.",
        ),
      }),
      expect.objectContaining({
        isbn: "9780441172719",
        candidate_id: 101,
        status: "added",
      }),
    ]);
  });

  it("surfaces possible partial default writes when a Shortlist bulk save fails", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/recommendations/bulk-feedback")) {
        return new Response(
          JSON.stringify({ detail: "Shortlist save timed out." }),
          { status: 503, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = (await actions.commitBatchIsbn({
      request: formRequest("commitBatchIsbn", {
        payload: JSON.stringify({
          destination: "shortlist",
          defaults: {
            owned: true,
            book_format: "print",
            shelf_location: "Study",
            acquisition_source: "Gift",
            tags: ["batch-import"],
          },
          items: [{ isbn: "9780441172719", candidate_id: 101, skip: false }],
        }),
      }),
    } as never)) as {
      message: string;
      batchIsbnCommit: {
        failedCount: number;
        results: Array<{ status: string; message: string }>;
      };
    };

    expect(result.batchIsbnCommit.failedCount).toBe(1);
    expect(result.batchIsbnCommit.results[0]).toEqual({
      isbn: "9780441172719",
      candidate_id: 101,
      status: "failed",
      message:
        "Bookward's recommendation engine is unavailable. Metadata or tags may have been partially saved.",
    });
    expect(result.message).toContain(
      "Metadata or tags may have been partially saved for failed books.",
    );
  });

  it("commitBatchIsbn emits a skipped result for duplicate-edition ISBNs sharing a candidate_id", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/api/recommendations/bulk-feedback")) {
        return new Response(
          JSON.stringify({ updated: 1, positions: [{ id: 301, shortlist_position: 1 }] }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = (await actions.commitBatchIsbn({
      request: formRequest("commitBatchIsbn", {
        payload: JSON.stringify({
          destination: "shortlist",
          defaults: {
            owned: false,
            book_format: "",
            shelf_location: "",
            acquisition_source: "",
            tags: [],
          },
          items: [
            { isbn: "9780441172719", candidate_id: 301, skip: false },
            { isbn: "9780141439518", candidate_id: 301, skip: false },
          ],
        }),
      }),
    } as never)) as {
      batchIsbnCommit: {
        addedCount: number;
        skippedCount: number;
        failedCount: number;
        results: Array<{ isbn: string; candidate_id: number; status: string; message: string }>;
      };
    };

    expect(result.batchIsbnCommit.addedCount).toBe(1);
    expect(result.batchIsbnCommit.skippedCount).toBe(1);
    expect(result.batchIsbnCommit.failedCount).toBe(0);
    expect(result.batchIsbnCommit.results).toEqual([
      expect.objectContaining({
        isbn: "9780141439518",
        candidate_id: 301,
        status: "skipped",
      }),
      expect.objectContaining({
        isbn: "9780441172719",
        candidate_id: 301,
        status: "added",
      }),
    ]);
  });

  it("commitBatchIsbn marks books as read after applying metadata and tags, preserving partial failures", async () => {
    const order: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      order.push(`${method} ${new URL(url).pathname}`);

      if (url.endsWith("/api/recommendations/202/read")) {
        return new Response(
          JSON.stringify({ detail: "Candidate 202 could not be marked read." }),
          { status: 404, headers: { "content-type": "application/json" } },
        );
      }
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    const payload = {
      destination: "read",
      defaults: {
        owned: true,
        book_format: "print",
        shelf_location: "Den",
        acquisition_source: "Gift",
        tags: ["favorites"],
      },
      items: [
        { isbn: "9780441172719", candidate_id: 201, skip: false },
        { isbn: "9791032305690", candidate_id: 202, skip: false },
      ],
    };

    const result = (await actions.commitBatchIsbn({
      request: formRequest("commitBatchIsbn", { payload: JSON.stringify(payload) }),
    } as never)) as {
      batchIsbnCommit: {
        addedCount: number;
        failedCount: number;
        results: Array<{ isbn: string; status: string; message: string }>;
      };
    };

    expect(order).toEqual([
      "PUT /api/recommendations/201/metadata",
      "PUT /api/recommendations/201/tags",
      "POST /api/recommendations/201/read",
      "PUT /api/recommendations/202/metadata",
      "PUT /api/recommendations/202/tags",
      "POST /api/recommendations/202/read",
    ]);
    expect(result.batchIsbnCommit.addedCount).toBe(1);
    expect(result.batchIsbnCommit.failedCount).toBe(1);
    expect(result.batchIsbnCommit.results).toEqual([
      expect.objectContaining({ isbn: "9780441172719", status: "added" }),
      expect.objectContaining({
        isbn: "9791032305690",
        status: "failed",
        message:
          "Candidate 202 could not be marked read. Metadata or tags may have been partially saved.",
      }),
    ]);
  });
});
