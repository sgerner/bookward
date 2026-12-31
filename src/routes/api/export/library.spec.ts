import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ENGINE_UNAVAILABLE_MESSAGE,
  SERVICE_AUTH_MISMATCH_CODE,
  SERVICE_AUTH_MISMATCH_MESSAGE,
  resetServiceAuthWarningState,
} from "#lib/server/engine.js";
import { withRequestContext } from "#lib/server/request-context.js";
import { GET } from "./library/+server";

afterEach(() => {
  resetServiceAuthWarningState();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("browser library export endpoint", () => {
  it("forwards format=csv, session and service headers, and returns a CSV attachment", async () => {
    vi.stubEnv("ENGINE_SERVICE_SECRET", "service-secret-123");
    const csv =
      "Title,Author,Rating,Status,Date Read,ISBN,Tags,Review,Note,Page Count,Read Count,Shortlist Position,Exclude From Recommendations,Source,Updated At\r\n" +
      "The Left Hand of Darkness,Ursula K. Le Guin,5,read,2025-01-15,9780441478125,sci-fi-classics,Classic,,304,1,,false,manual,2025-01-15 10:00:00\r\n";
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(csv, {
        status: 200,
        headers: {
          "content-type": "text/csv; charset=utf-8",
          "content-disposition":
            'attachment; filename="bookward-library-2025-03-04.csv"',
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await withRequestContext(
      { sessionToken: "session-abc", clientIp: "198.51.100.7" },
      () =>
        GET({
          url: new URL("http://localhost/api/export/library?format=csv"),
        } as never),
    );

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/csv; charset=utf-8");
    expect(response.headers.get("content-disposition")).toBe(
      'attachment; filename="bookward-library-2025-03-04.csv"',
    );
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(await response.text()).toBe(csv);

    const [target, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(target).toBe("http://127.0.0.1:8000/api/export/library?format=csv");
    const forwarded = new Headers(init.headers);
    expect(forwarded.get("accept")).toBe("text/csv");
    expect(forwarded.get("x-bookward-service")).toBe("service-secret-123");
    expect(forwarded.get("x-bookward-session")).toBe("session-abc");
    expect(forwarded.get("x-bookward-client-ip")).toBe("198.51.100.7");
  });

  it("forwards format=json and preserves JSON attachment headers", async () => {
    const jsonPayload = JSON.stringify({
      schema_version: 1,
      exported_at: "2025-03-04T12:00:00Z",
      reads: [],
      shortlist: [],
      decisions: [],
    });
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(jsonPayload, {
        status: 200,
        headers: {
          "content-type": "application/json; charset=utf-8",
          "content-disposition":
            'attachment; filename="bookward-library-2025-03-04.json"',
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET({
      url: new URL("http://localhost/api/export/library?format=json"),
    } as never);

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe(
      "application/json; charset=utf-8",
    );
    expect(response.headers.get("content-disposition")).toBe(
      'attachment; filename="bookward-library-2025-03-04.json"',
    );
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(await response.text()).toBe(jsonPayload);

    const [target, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(target).toBe("http://127.0.0.1:8000/api/export/library?format=json");
    expect(new Headers(init.headers).get("accept")).toBe("application/json");
  });

  it("forwards format=markdown_zip with Accept: application/zip and preserves exact binary ZIP bytes", async () => {
    const rawZipBytes = new Uint8Array([
      0x50, 0x4b, 0x03, 0x04, 0xff, 0xfe, 0x80, 0x00, 0xde, 0xad, 0xbe, 0xef,
    ]);
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(rawZipBytes, {
        status: 200,
        headers: {
          "content-type": "application/zip",
          "content-disposition":
            'attachment; filename="bookward-library-2026-05-10.zip"',
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET({
      url: new URL("http://localhost/api/export/library?format=markdown_zip"),
    } as never);

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("application/zip");
    expect(response.headers.get("content-disposition")).toBe(
      'attachment; filename="bookward-library-2026-05-10.zip"',
    );
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(new Uint8Array(await response.arrayBuffer())).toEqual(rawZipBytes);

    const [target, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(target).toBe(
      "http://127.0.0.1:8000/api/export/library?format=markdown_zip",
    );
    expect(new Headers(init.headers).get("accept")).toBe("application/zip");
  });

  it("uses application/zip and .zip fallback headers when upstream omits them for markdown_zip", async () => {
    const rawZipBytes = new Uint8Array([0x50, 0x4b, 0x05, 0x06, 0x00, 0x00]);
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(rawZipBytes, {
        status: 200,
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET({
      url: new URL("http://localhost/api/export/library?format=markdown_zip"),
    } as never);

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("application/zip");
    expect(response.headers.get("content-disposition")).toBe(
      'attachment; filename="bookward-library.zip"',
    );
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(new Uint8Array(await response.arrayBuffer())).toEqual(rawZipBytes);
  });

  it("forwards format=html with Accept: text/html and preserves HTML attachment headers", async () => {
    const htmlPayload = "<!DOCTYPE html><html lang=\"en\"><body>Catalog</body></html>";
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(htmlPayload, {
        status: 200,
        headers: {
          "content-type": "text/html; charset=utf-8",
          "content-disposition":
            'attachment; filename="bookward-library-2026-05-10.html"',
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET({
      url: new URL("http://localhost/api/export/library?format=html"),
    } as never);

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/html; charset=utf-8");
    expect(response.headers.get("content-disposition")).toBe(
      'attachment; filename="bookward-library-2026-05-10.html"',
    );
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(await response.text()).toBe(htmlPayload);

    const [target, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(target).toBe("http://127.0.0.1:8000/api/export/library?format=html");
    expect(new Headers(init.headers).get("accept")).toBe("text/html");
  });

  it("uses text/html and .html fallback headers when upstream omits them for format=html", async () => {
    const htmlPayload = "<!DOCTYPE html><html></html>";
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(new TextEncoder().encode(htmlPayload), {
        status: 200,
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET({
      url: new URL("http://localhost/api/export/library?format=html"),
    } as never);

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/html; charset=utf-8");
    expect(response.headers.get("content-disposition")).toBe(
      'attachment; filename="bookward-library.html"',
    );
    expect(await response.text()).toBe(htmlPayload);
  });

  it("forwards pkm_preset, filename_pattern, and folder_layout query parameters for markdown_zip", async () => {
    const rawZipBytes = new Uint8Array([0x50, 0x4b, 0x03, 0x04]);
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(rawZipBytes, {
        status: 200,
        headers: {
          "content-type": "application/zip",
          "content-disposition":
            'attachment; filename="bookward-library-2026-05-10.zip"',
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET({
      url: new URL(
        "http://localhost/api/export/library?format=markdown_zip&pkm_preset=logseq&filename_pattern=author_title&folder_layout=flat",
      ),
    } as never);

    expect(response.status).toBe(200);
    expect(new Uint8Array(await response.arrayBuffer())).toEqual(rawZipBytes);

    const [target, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(target).toBe(
      "http://127.0.0.1:8000/api/export/library?format=markdown_zip&pkm_preset=logseq&filename_pattern=author_title&folder_layout=flat",
    );
    expect(new Headers(init.headers).get("accept")).toBe("application/zip");
  });

  it("forwards upstream 400 validation errors with private no-store caching", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          detail:
            "Unsupported export format. Use 'csv', 'json', or 'markdown_zip'.",
        }),
        {
          status: 400,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET({
      url: new URL("http://localhost/api/export/library?format=xml"),
    } as never);

    expect(response.status).toBe(400);
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    await expect(response.json()).resolves.toEqual({
      detail:
        "Unsupported export format. Use 'csv', 'json', or 'markdown_zip'.",
      message:
        "Unsupported export format. Use 'csv', 'json', or 'markdown_zip'.",
    });
  });

  it("sanitizes upstream error responses and handles engine unavailability", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            detail: "RuntimeError: failed reading /data/afterword.db",
          }),
          {
            status: 500,
            headers: { "content-type": "application/json" },
          },
        ),
      )
      .mockRejectedValueOnce(new Error("connect ECONNREFUSED"));
    vi.stubGlobal("fetch", fetchMock);

    const errorRes = await GET({
      url: new URL("http://localhost/api/export/library?format=csv"),
    } as never);
    expect(errorRes.status).toBe(502);
    expect(errorRes.headers.get("cache-control")).toBe("private, no-store");
    await expect(errorRes.json()).resolves.toEqual({
      detail: ENGINE_UNAVAILABLE_MESSAGE,
      message: ENGINE_UNAVAILABLE_MESSAGE,
    });

    const offlineRes = await GET({
      url: new URL("http://localhost/api/export/library?format=csv"),
    } as never);
    expect(offlineRes.status).toBe(503);
    expect(offlineRes.headers.get("cache-control")).toBe("private, no-store");
    await expect(offlineRes.json()).resolves.toEqual({
      detail: ENGINE_UNAVAILABLE_MESSAGE,
      message: ENGINE_UNAVAILABLE_MESSAGE,
    });
  });

  it("trims ENGINE_SERVICE_SECRET and maps upstream 403 service_auth_mismatch to HTTP 503", async () => {
    const secret = ["library", "export", "secret"].join("-");
    vi.stubEnv("ENGINE_SERVICE_SECRET", `  ${secret}  `);
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const fetchMock = vi.fn().mockResolvedValue(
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
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET({
      url: new URL("http://localhost/api/export/library?format=csv"),
    } as never);
    expect(response.status).toBe(503);
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    await expect(response.json()).resolves.toEqual({
      detail: SERVICE_AUTH_MISMATCH_MESSAGE,
      message: SERVICE_AUTH_MISMATCH_MESSAGE,
      code: SERVICE_AUTH_MISMATCH_CODE,
    });

    const [, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(new Headers(init.headers).get("x-bookward-service")).toBe(secret);
    expect(warnSpy).toHaveBeenCalledTimes(1);
    expect(warnSpy.mock.calls[0]?.[0]).not.toContain(secret);
  });
});
