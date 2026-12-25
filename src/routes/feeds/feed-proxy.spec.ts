import { afterEach, describe, expect, it, vi } from "vitest";
import { ENGINE_UNAVAILABLE_MESSAGE } from "../../lib/server/engine.js";
import { GET, HEAD } from "./[...path]/+server.js";

function feedEvent(
  path: string | undefined,
  options: { method?: string; search?: string; headers?: Record<string, string> } = {},
) {
  const method = options.method ?? "GET";
  const search = options.search ?? "";
  const url = new URL(`http://afterword.test/feeds/${path ?? ""}${search}`);
  return {
    params: { path },
    url,
    request: new Request(url, { method, headers: options.headers }),
    getClientAddress: () => "127.0.0.1",
  };
}

describe("/feeds/[...path] proxy", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("proxies GET Atom feeds with ETag and security headers", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response('<?xml version="1.0"?><feed/>', {
        status: 200,
        headers: {
          "content-type": "application/atom+xml; charset=utf-8",
          etag: '"abc123"',
          "cache-control": "private, no-store",
          "referrer-policy": "no-referrer",
        },
      }),
    );

    const response = await GET(
      feedEvent("bkf_sample/discover.atom", {
        search: "?limit=25",
        headers: { accept: "application/atom+xml" },
      }) as never,
    );

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [target, init] = fetchSpy.mock.calls[0]!;
    expect(target).toBe("http://127.0.0.1:8000/feeds/bkf_sample/discover.atom?limit=25");
    expect(init?.method).toBe("GET");
    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("application/atom+xml; charset=utf-8");
    expect(response.headers.get("etag")).toBe('"abc123"');
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(response.headers.get("referrer-policy")).toBe("no-referrer");
    expect(await response.text()).toContain("<feed/>");
  });

  it("proxies HEAD and 304 Not Modified responses without a body", async () => {
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(null, {
          status: 200,
          headers: {
            "content-type": "application/atom+xml; charset=utf-8",
            etag: '"abc123"',
          },
        }),
      )
      .mockResolvedValueOnce(
        new Response(null, {
          status: 304,
          headers: { etag: '"abc123"' },
        }),
      );

    const headResponse = await HEAD(
      feedEvent("bkf_sample/shortlist.atom", { method: "HEAD" }) as never,
    );
    expect(headResponse.status).toBe(200);
    expect(await headResponse.text()).toBe("");
    expect(headResponse.headers.get("etag")).toBe('"abc123"');
    expect(headResponse.headers.get("referrer-policy")).toBe("no-referrer");

    const notModified = await GET(
      feedEvent("bkf_sample/shortlist.atom", {
        headers: { "if-none-match": '"abc123"' },
      }) as never,
    );
    expect(notModified.status).toBe(304);
    expect(await notModified.text()).toBe("");
    expect(notModified.headers.get("etag")).toBe('"abc123"');
    expect(notModified.headers.get("cache-control")).toBe("private, no-store");
  });

  it("rejects traversal paths with 404 without calling upstream", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const response = await GET(feedEvent("bkf_sample/../settings") as never);

    expect(fetchSpy).not.toHaveBeenCalled();
    expect(response.status).toBe(404);
    expect(response.headers.get("referrer-policy")).toBe("no-referrer");
  });

  it("passes through 401 errors with sanitized JSON", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ detail: "A valid feed token is required" }), {
        status: 401,
        headers: { "content-type": "application/json" },
      }),
    );

    const response = await GET(feedEvent("bkf_revoked/discover.atom") as never);
    expect(response.status).toBe(401);
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(response.headers.get("referrer-policy")).toBe("no-referrer");
    expect(await response.json()).toEqual({ detail: "A valid feed token is required" });
  });

  it("preserves 503 feed token busy responses with Retry-After while failing closed on raw 503 errors", async () => {
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({ detail: "Feed token verification is busy. Try again shortly." }),
          {
            status: 503,
            headers: {
              "content-type": "application/json",
              "retry-after": "1",
            },
          },
        ),
      )
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "sqlite3.OperationalError: database is locked" }), {
          status: 503,
          headers: { "content-type": "application/json" },
        }),
      );

    const busyResponse = await GET(feedEvent("bkf_sample/discover.atom") as never);
    expect(busyResponse.status).toBe(503);
    expect(busyResponse.headers.get("retry-after")).toBe("1");
    expect(busyResponse.headers.get("cache-control")).toBe("private, no-store");
    expect(busyResponse.headers.get("referrer-policy")).toBe("no-referrer");
    expect(await busyResponse.json()).toEqual({
      detail: "Feed token verification is busy. Try again shortly.",
    });

    const rawErrorResponse = await GET(feedEvent("bkf_sample/discover.atom") as never);
    expect(rawErrorResponse.status).toBe(503);
    expect(await rawErrorResponse.json()).toEqual({
      detail: ENGINE_UNAVAILABLE_MESSAGE,
    });
  });

  it("passes through OPDS 1.2 navigation, acquisition, and OpenSearch media types and queries", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response('<?xml version="1.0"?><feed/>', {
          status: 200,
          headers: {
            "content-type": "application/atom+xml;profile=opds-catalog;kind=navigation; charset=utf-8",
            etag: '"nav123"',
          },
        }),
      )
      .mockResolvedValueOnce(
        new Response('<?xml version="1.0"?><feed/>', {
          status: 200,
          headers: {
            "content-type": "application/atom+xml;profile=opds-catalog;kind=acquisition; charset=utf-8",
            etag: '"acq456"',
          },
        }),
      )
      .mockResolvedValueOnce(
        new Response('<?xml version="1.0"?><OpenSearchDescription/>', {
          status: 200,
          headers: {
            "content-type": "application/opensearchdescription+xml; charset=utf-8",
            etag: '"os789"',
          },
        }),
      );

    const navResponse = await GET(feedEvent("bkf_sample/opds") as never);
    expect(navResponse.status).toBe(200);
    expect(navResponse.headers.get("content-type")).toBe(
      "application/atom+xml;profile=opds-catalog;kind=navigation; charset=utf-8",
    );
    expect(navResponse.headers.get("etag")).toBe('"nav123"');
    expect(navResponse.headers.get("cache-control")).toBe("private, no-store");
    expect(navResponse.headers.get("referrer-policy")).toBe("no-referrer");

    const searchResponse = await GET(
      feedEvent("bkf_sample/opds/search", { search: "?q=orbital" }) as never,
    );
    expect(searchResponse.status).toBe(200);
    expect(searchResponse.headers.get("content-type")).toBe(
      "application/atom+xml;profile=opds-catalog;kind=acquisition; charset=utf-8",
    );
    expect(fetchSpy.mock.calls[1]?.[0]).toBe(
      "http://127.0.0.1:8000/feeds/bkf_sample/opds/search?q=orbital",
    );

    const osResponse = await GET(feedEvent("bkf_sample/opds/opensearch.xml") as never);
    expect(osResponse.status).toBe(200);
    expect(osResponse.headers.get("content-type")).toBe(
      "application/opensearchdescription+xml; charset=utf-8",
    );
    expect(osResponse.headers.get("etag")).toBe('"os789"');
  });
});
