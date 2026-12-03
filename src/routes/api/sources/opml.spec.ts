import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ENGINE_UNAVAILABLE_MESSAGE,
  SERVICE_AUTH_MISMATCH_CODE,
  SERVICE_AUTH_MISMATCH_MESSAGE,
  resetServiceAuthWarningState,
} from "#lib/server/engine.js";
import { withRequestContext } from "#lib/server/request-context.js";
import { GET } from "./opml/+server";

afterEach(() => {
  resetServiceAuthWarningState();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("browser OPML export endpoint", () => {
  it("forwards session and service headers and returns an attachment XML response", async () => {
    vi.stubEnv("ENGINE_SERVICE_SECRET", "service-secret-123");
    const xml =
      '<?xml version="1.0" encoding="utf-8"?>\n<opml version="2.0"><head><title>Bookward sources</title></head><body/></opml>\n';
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(xml, {
        status: 200,
        headers: {
          "content-type": "application/xml; charset=utf-8",
          "content-disposition": 'attachment; filename="bookward-sources.opml"',
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await withRequestContext(
      { sessionToken: "session-abc", clientIp: "198.51.100.7" },
      () => GET({} as never),
    );

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe(
      "application/xml; charset=utf-8",
    );
    expect(response.headers.get("content-disposition")).toBe(
      'attachment; filename="bookward-sources.opml"',
    );
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(await response.text()).toBe(xml);

    const [target, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(target).toBe("http://127.0.0.1:8000/api/sources/opml");
    const forwarded = new Headers(init.headers);
    expect(forwarded.get("x-bookward-service")).toBe("service-secret-123");
    expect(forwarded.get("x-bookward-session")).toBe("session-abc");
    expect(forwarded.get("x-bookward-client-ip")).toBe("198.51.100.7");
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

    const errorRes = await GET({} as never);
    expect(errorRes.status).toBe(502);
    expect(errorRes.headers.get("cache-control")).toBe("private, no-store");
    await expect(errorRes.json()).resolves.toEqual({
      detail: ENGINE_UNAVAILABLE_MESSAGE,
      message: ENGINE_UNAVAILABLE_MESSAGE,
    });

    const offlineRes = await GET({} as never);
    expect(offlineRes.status).toBe(503);
    await expect(offlineRes.json()).resolves.toEqual({
      detail: ENGINE_UNAVAILABLE_MESSAGE,
      message: ENGINE_UNAVAILABLE_MESSAGE,
    });
  });

  it("trims ENGINE_SERVICE_SECRET and maps upstream 403 service_auth_mismatch to HTTP 503", async () => {
    const secret = ["opml", "service", "secret"].join("-");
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

    const response = await GET({} as never);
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
