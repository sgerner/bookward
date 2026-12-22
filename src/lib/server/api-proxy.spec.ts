import { afterEach, describe, expect, it, vi } from "vitest";
import { proxyApi } from "./api-proxy";
import {
  ENGINE_UNAVAILABLE_MESSAGE,
  LIBRARR_REQUEST_TIMEOUT_MS,
  LIBRARR_STREAM_TIMEOUT_MS,
  SERVICE_AUTH_MISMATCH_CODE,
  resetServiceAuthWarningState,
} from "./engine";

afterEach(() => {
  resetServiceAuthWarningState();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

const eventFor = (request: Request, path = "recommendations") =>
  ({ request, url: new URL(request.url), params: { path } }) as never;

describe("public API proxy", () => {
  it("forwards the request path, body, and token headers to the engine", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ ok: true }), {
        status: 201,
        headers: { "content-type": "application/json", etag: '"bookward"' },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const request = new Request(
      "http://bookward.test/api/v1/recommendations?limit=2",
      {
        method: "POST",
        headers: {
          accept: "application/json",
          authorization: "Bearer bkw_test",
          "content-type": "application/json",
          "idempotency-key": "request-1",
          "x-bookward-service": "client-controlled-secret",
          "x-api-key": "bkw_test",
          origin: "https://client.example",
        },
        body: JSON.stringify({ action: "save" }),
      },
    );

    const response = await proxyApi(eventFor(request));
    expect(response.status).toBe(201);
    expect(await response.json()).toEqual({ ok: true });
    expect(response.headers.get("access-control-allow-origin")).toBe(
      "https://client.example",
    );
    expect(response.headers.get("etag")).toBe('"bookward"');

    const [target, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(target).toBe(
      "http://127.0.0.1:8000/api/v1/recommendations?limit=2",
    );
    expect(init.method).toBe("POST");
    const forwarded = new Headers(init.headers);
    expect(forwarded.get("authorization")).toBe("Bearer bkw_test");
    expect(forwarded.get("x-api-key")).toBe("bkw_test");
    expect(forwarded.get("idempotency-key")).toBe("request-1");
    expect(forwarded.get("x-bookward-service")).not.toBe("client-controlled-secret");
    expect(await new Response(init.body).json()).toEqual({ action: "save" });
  });

  it("answers CORS preflight without contacting the engine", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const request = new Request("http://bookward.test/api/v1/recommendations", {
      method: "OPTIONS",
      headers: {
        origin: "https://client.example",
        "access-control-request-method": "GET",
      },
    });

    const response = await proxyApi(eventFor(request));
    expect(response.status).toBe(204);
    expect(response.headers.get("access-control-allow-origin")).toBe(
      "https://client.example",
    );
    expect(response.headers.get("access-control-allow-methods")).toContain(
      "GET",
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not advertise mutating methods on the read-only API root", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const request = new Request("http://bookward.test/api/v1", {
      method: "OPTIONS",
      headers: {
        origin: "https://client.example",
        "access-control-request-method": "POST",
      },
    });

    const response = await proxyApi({
      request,
      url: new URL(request.url),
      params: {},
    } as never);

    expect(response.status).toBe(204);
    expect(response.headers.get("access-control-allow-methods")).toBe(
      "GET, OPTIONS",
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("rejects dot-segment paths before they can escape the versioned API", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const request = new Request(
      "http://bookward.test/api/v1/%2e%2e/settings/api-tokens",
      { headers: { origin: "https://client.example" } },
    );

    const response = await proxyApi({
      request,
      url: new URL(request.url),
      params: { path: "../settings/api-tokens" },
    } as never);

    expect(response.status).toBe(404);
    expect(await response.json()).toEqual({ detail: "Invalid API path" });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("preserves percent escapes that SvelteKit has already decoded once", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}"));
    vi.stubGlobal("fetch", fetchMock);
    const request = new Request(
      "http://bookward.test/api/v1/reports%252Fprivate?format=json",
    );

    await proxyApi(eventFor(request, "reports%2Fprivate"));

    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      "http://127.0.0.1:8000/api/v1/reports%252Fprivate?format=json",
    );
  });

  it("forwards literal percent text in a decoded route segment", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}"));
    vi.stubGlobal("fetch", fetchMock);
    const request = new Request("http://bookward.test/api/v1/items%25ZZ");

    const response = await proxyApi(eventFor(request, "items%ZZ"));

    expect(response.status).toBe(200);
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      "http://127.0.0.1:8000/api/v1/items%25ZZ",
    );
  });

  it("preserves the engine auth challenge for API clients", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ detail: "A valid API token is required" }), {
          status: 401,
          headers: {
            "content-type": "application/json",
            "www-authenticate": "Bearer",
          },
        }),
      ),
    );
    const response = await proxyApi(
      eventFor(new Request("http://bookward.test/api/v1/recommendations")),
    );

    expect(response.status).toBe(401);
    expect(response.headers.get("www-authenticate")).toBe("Bearer");
  });

  it("returns a CORS-compatible 503 when the engine is unavailable", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("offline")));
    const request = new Request("http://bookward.test/api/v1/health", {
      headers: { origin: "https://client.example" },
    });

    const response = await proxyApi(eventFor(request, "health"));
    expect(response.status).toBe(503);
    expect(await response.json()).toEqual({ detail: "Bookward API is unavailable" });
    expect(response.headers.get("cache-control")).toBe("no-store");
    expect(response.headers.get("access-control-allow-origin")).toBe(
      "https://client.example",
    );
  });

  it("forwards recommendation pagination and run headers to API v1 callers", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify([]), {
          status: 200,
          headers: {
            "content-type": "application/json",
            "x-bookward-has-more": "true",
            "x-bookward-recommendation-run": "run-v1-abc",
          },
        }),
      ),
    );
    const request = new Request(
      "http://bookward.test/api/v1/recommendations?status=recommended&limit=8&offset=24",
      { headers: { origin: "https://client.example" } },
    );

    const response = await proxyApi(eventFor(request));
    expect(response.status).toBe(200);
    expect(response.headers.get("x-bookward-has-more")).toBe("true");
    expect(response.headers.get("x-bookward-recommendation-run")).toBe("run-v1-abc");
    expect(response.headers.get("access-control-expose-headers")).toContain(
      "X-Bookward-Has-More",
    );
  });

  it("sanitizes raw 5xx details, secrets, local paths, and 422 validation errors on non-2xx upstream API responses", async () => {
    const proxySecret = ["internal", "proxy", "fixture"].join("-");
    const leakedApiTok = ["bkw", "fixture", "999"].join("_");
    vi.stubEnv("ENGINE_SERVICE_SECRET", proxySecret);

    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: "RuntimeError: internal failure at /app/engine/afterword_engine/main.py",
          }),
          {
            status: 500,
            headers: { "content-type": "application/json" },
          },
        ),
      ).mockResolvedValueOnce(
        new Response("Bad Gateway: upstream 127.0.0.1:8000 closed connection", {
          status: 502,
          headers: { "content-type": "text/plain" },
        }),
      ).mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: `Invalid header ${proxySecret} for ${leakedApiTok}`,
          }),
          {
            status: 403,
            headers: { "content-type": "application/json" },
          },
        ),
      ).mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: [
              {
                type: "less_than_equal",
                loc: ["query", "limit"],
                msg: "Input should be less than or equal to 100",
                input: "9999",
              },
              {
                type: "value_error",
                loc: ["body", "path"],
                msg: "PermissionError: /etc/bookward/config.toml",
              },
            ],
          }),
            {
              status: 422,
              headers: { "content-type": "application/json" },
            },
          ),
        )
        .mockResolvedValueOnce(
          new Response(
            JSON.stringify({
              detail: "API token verification is busy. Try again shortly.",
            }),
            {
              status: 503,
              headers: {
                "content-type": "application/json",
                "retry-after": "1",
              },
            },
          ),
        ),
    );

    const req500 = new Request("http://bookward.test/api/v1/recommendations", {
      headers: { origin: "https://client.example" },
    });
    const res500 = await proxyApi(eventFor(req500));
    expect(res500.status).toBe(500);
    expect(res500.headers.get("cache-control")).toBe("no-store");
    expect(res500.headers.get("access-control-allow-origin")).toBe("https://client.example");
    await expect(res500.json()).resolves.toEqual({ detail: ENGINE_UNAVAILABLE_MESSAGE });

    const res502 = await proxyApi(
      eventFor(new Request("http://bookward.test/api/v1/recommendations")),
    );
    expect(res502.status).toBe(502);
    await expect(res502.json()).resolves.toEqual({ detail: ENGINE_UNAVAILABLE_MESSAGE });

    const res403 = await proxyApi(
      eventFor(new Request("http://bookward.test/api/v1/recommendations")),
    );
    expect(res403.status).toBe(403);
    await expect(res403.json()).resolves.toEqual({
      detail: "Invalid header [redacted] for [redacted]",
    });

    const res422 = await proxyApi(
      eventFor(new Request("http://bookward.test/api/v1/recommendations?limit=9999")),
    );
    expect(res422.status).toBe(422);
    await expect(res422.json()).resolves.toEqual({
      detail: [
        {
          type: "less_than_equal",
          loc: ["query", "limit"],
          msg: "Input should be less than or equal to 100",
        },
        {
          type: "value_error",
          loc: ["body", "path"],
          msg: "The request could not be completed.",
        },
      ],
    });

    const res503Busy = await proxyApi(
      eventFor(new Request("http://bookward.test/api/v1/recommendations")),
    );
    expect(res503Busy.status).toBe(503);
    expect(res503Busy.headers.get("retry-after")).toBe("1");
    await expect(res503Busy.json()).resolves.toEqual({
      detail: "API token verification is busy. Try again shortly.",
    });
  });

  it("maps upstream 403 service_auth_mismatch to HTTP 503 with rate-limited warning and no secret leakage", async () => {
    const proxySecret = ["proxy", "mismatch", "fixture"].join("-");
    vi.stubEnv("ENGINE_SERVICE_SECRET", `  ${proxySecret}  `);
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const fetchMock = vi.fn().mockImplementation(() =>
      Promise.resolve(
        new Response(
          JSON.stringify({
            detail: "Engine service authentication mismatch.",
            code: SERVICE_AUTH_MISMATCH_CODE,
          }),
          {
            status: 403,
            headers: {
              "content-type": "application/json",
              "x-bookward-error-code": SERVICE_AUTH_MISMATCH_CODE,
            },
          },
        ),
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const resGet = await proxyApi(
      eventFor(
        new Request("http://bookward.test/api/v1/recommendations", {
          headers: { origin: "https://client.example" },
        }),
      ),
    );
    expect(resGet.status).toBe(503);
    expect(resGet.headers.get("cache-control")).toBe("no-store");
    expect(resGet.headers.get("access-control-allow-origin")).toBe("https://client.example");
    const body = await resGet.json();
    expect(body).toEqual({
      detail: "Bookward API is unavailable",
      code: SERVICE_AUTH_MISMATCH_CODE,
    });
    expect(JSON.stringify(body)).not.toContain(proxySecret);

    const resHead = await proxyApi(
      eventFor(
        new Request("http://bookward.test/api/v1/recommendations", {
          method: "HEAD",
        }),
      ),
    );
    expect(resHead.status).toBe(503);
    expect(warnSpy).toHaveBeenCalledTimes(1);
    expect(warnSpy.mock.calls[0]?.[0]).not.toContain(proxySecret);
  });

  it("forwards content-disposition and XML content-type for OPML exports", async () => {
    const opmlXml = '<?xml version="1.0" encoding="utf-8"?><opml version="2.0"><head><title>Bookward sources</title></head><body/></opml>';
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(opmlXml, {
          status: 200,
          headers: {
            "content-type": "application/xml; charset=utf-8",
            "content-disposition": 'attachment; filename="bookward-sources.opml"',
          },
        }),
      ),
    );

    const request = new Request("http://bookward.test/api/v1/sources/opml", {
      headers: { authorization: "Bearer bkw_test" },
    });
    const response = await proxyApi(eventFor(request, "sources/opml"));
    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe(
      "application/xml; charset=utf-8",
    );
    expect(response.headers.get("content-disposition")).toBe(
      'attachment; filename="bookward-sources.opml"',
    );
    expect(await response.text()).toBe(opmlXml);
  });

  it("proxies Swagger UI HTML, OpenAPI JSON, and vendored JS/CSS assets with preserved content-type headers", async () => {
    const cases = [
      {
        path: "docs",
        contentType: "text/html; charset=utf-8",
        body: "<!DOCTYPE html><title>Bookward API</title>",
      },
      {
        path: "openapi.json",
        contentType: "application/json",
        body: JSON.stringify({ openapi: "3.1.0", paths: { "/api/v1/recommendations": {} } }),
      },
      {
        path: "docs/assets/swagger-ui.css",
        contentType: "text/css; charset=utf-8",
        body: ".swagger-ui { color: inherit; }",
      },
      {
        path: "docs/assets/swagger-ui-bundle.js",
        contentType: "application/javascript; charset=utf-8",
        body: "window.SwaggerUIBundle = {};",
      },
    ];

    const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
      const matched = cases.find((entry) => url.endsWith(`/api/v1/${entry.path}`));
      if (!matched) return new Response("Not Found", { status: 404 });
      return new Response(init?.method === "HEAD" ? null : matched.body, {
        status: 200,
        headers: {
          "content-type": matched.contentType,
          "cache-control": "public, max-age=300",
        },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    for (const entry of cases) {
      const request = new Request(`http://bookward.test/api/v1/${entry.path}`);
      const response = await proxyApi(eventFor(request, entry.path));
      expect(response.status).toBe(200);
      expect(response.headers.get("content-type")).toBe(entry.contentType);
      expect(response.headers.get("cache-control")).toBe("public, max-age=300");
      expect(await response.text()).toBe(entry.body);

      const headResponse = await proxyApi(
        eventFor(new Request(`http://bookward.test/api/v1/${entry.path}`, { method: "HEAD" }), entry.path),
      );
      expect(headResponse.status).toBe(200);
      expect(headResponse.headers.get("content-type")).toBe(entry.contentType);
    }
  });

  it("applies route-aware timeout headroom for Librarr routes and keeps 30s default for standard routes", async () => {
    const timeoutSpy = vi.spyOn(AbortSignal, "timeout");
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      if (url.includes("/api/v1/librarr/search/stream")) {
        return new Response("event: complete\ndata: {}\n\n", {
          status: 200,
          headers: { "content-type": "text/event-stream; charset=utf-8" },
        });
      }
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    await proxyApi(
      eventFor(
        new Request("http://bookward.test/api/v1/librarr/search/stream?q=dune&media_type=ebook"),
        "librarr/search/stream",
      ),
    );
    await proxyApi(
      eventFor(
        new Request("http://bookward.test/api/v1/librarr/search?q=dune&media_type=ebook"),
        "librarr/search",
      ),
    );
    await proxyApi(
      eventFor(
        new Request("http://bookward.test/api/v1/librarr/download", {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify({ media_type: "ebook", result: { id: "1" } }),
        }),
        "librarr/download",
      ),
    );
    await proxyApi(
      eventFor(new Request("http://bookward.test/api/v1/recommendations"), "recommendations"),
    );

    expect(timeoutSpy).toHaveBeenNthCalledWith(1, LIBRARR_STREAM_TIMEOUT_MS);
    expect(timeoutSpy).toHaveBeenNthCalledWith(2, LIBRARR_REQUEST_TIMEOUT_MS);
    expect(timeoutSpy).toHaveBeenNthCalledWith(3, LIBRARR_REQUEST_TIMEOUT_MS);
    expect(timeoutSpy).toHaveBeenNthCalledWith(4, 30_000);
  });

  it("propagates client disconnects via AbortSignal.any and passes through HTTP 502 Librarr errors", async () => {
    let capturedSignal: AbortSignal | null | undefined;
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(async (_url: string, init?: RequestInit) => {
        capturedSignal = init?.signal;
        return new Response("event: started\ndata: {}\n\n", {
          status: 200,
          headers: { "content-type": "text/event-stream; charset=utf-8" },
        });
      })
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ detail: "Librarr search failed: timed out" }), {
          status: 502,
          headers: { "content-type": "application/json" },
        }),
      );
    vi.stubGlobal("fetch", fetchMock);

    const controller = new AbortController();
    const streamResponse = await proxyApi(
      eventFor(
        new Request("http://bookward.test/api/v1/librarr/search/stream?q=dune&media_type=ebook", {
          signal: controller.signal,
        }),
        "librarr/search/stream",
      ),
    );
    expect(streamResponse.status).toBe(200);
    expect(capturedSignal).toBeDefined();
    expect(capturedSignal?.aborted).toBe(false);
    controller.abort(new Error("client disconnected"));
    expect(capturedSignal?.aborted).toBe(true);

    const errResponse = await proxyApi(
      eventFor(
        new Request("http://bookward.test/api/v1/librarr/search?q=dune&media_type=ebook"),
        "librarr/search",
      ),
    );
    expect(errResponse.status).toBe(502);
    await expect(errResponse.json()).resolves.toEqual({
      detail: "Librarr search failed: timed out",
    });
  });
});
