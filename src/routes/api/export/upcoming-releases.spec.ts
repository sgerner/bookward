import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ENGINE_UNAVAILABLE_MESSAGE,
  SERVICE_AUTH_MISMATCH_CODE,
  SERVICE_AUTH_MISMATCH_MESSAGE,
  resetServiceAuthWarningState,
} from "#lib/server/engine.js";
import { withRequestContext } from "#lib/server/request-context.js";
import { GET } from "./upcoming-releases/+server";

afterEach(() => {
  resetServiceAuthWarningState();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("browser upcoming releases calendar export endpoint", () => {
  it("forwards scope, author_familiarity, session and service headers, and returns an .ics attachment", async () => {
    vi.stubEnv("ENGINE_SERVICE_SECRET", "service-secret-123");
    const ics = [
      "BEGIN:VCALENDAR",
      "VERSION:2.0",
      "PRODID:-//Bookward//Upcoming Releases//EN",
      "BEGIN:VEVENT",
      "UID:bookward-release-42@bookward.local",
      "DTSTART;VALUE=DATE:20270615",
      "DTEND;VALUE=DATE:20270616",
      "SUMMARY:Starlight Horizon — Ursula K. Le Guin",
      "END:VEVENT",
      "END:VCALENDAR",
      "",
    ].join("\r\n");
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(ics, {
        status: 200,
        headers: {
          "content-type": "text/calendar; charset=utf-8",
          "content-disposition":
            'attachment; filename="bookward-upcoming-shortlist-2027-01-10.ics"',
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await withRequestContext(
      { sessionToken: "session-abc", clientIp: "198.51.100.7" },
      () =>
        GET({
          url: new URL(
            "http://localhost/api/export/upcoming-releases?scope=shortlist&author_familiarity=followed_authors",
          ),
        } as never),
    );

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/calendar; charset=utf-8");
    expect(response.headers.get("content-disposition")).toBe(
      'attachment; filename="bookward-upcoming-shortlist-2027-01-10.ics"',
    );
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(await response.text()).toBe(ics);

    const [target, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(target).toBe(
      "http://127.0.0.1:8000/api/export/upcoming-releases.ics?scope=shortlist&author_familiarity=followed_authors",
    );
    const forwarded = new Headers(init.headers);
    expect(forwarded.get("accept")).toBe("text/calendar");
    expect(forwarded.get("x-bookward-service")).toBe("service-secret-123");
    expect(forwarded.get("x-bookward-session")).toBe("session-abc");
    expect(forwarded.get("x-bookward-client-ip")).toBe("198.51.100.7");
  });

  it("uses fallback text/calendar headers when upstream omits them and works without query params", async () => {
    const emptyCalendar =
      "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Bookward//Upcoming Releases//EN\r\nEND:VCALENDAR\r\n";
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(emptyCalendar, {
        status: 200,
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET({
      url: new URL("http://localhost/api/export/upcoming-releases"),
    } as never);

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/calendar; charset=utf-8");
    expect(response.headers.get("content-disposition")).toBe(
      'attachment; filename="bookward-upcoming-releases.ics"',
    );
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(await response.text()).toBe(emptyCalendar);

    const [target, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(target).toBe("http://127.0.0.1:8000/api/export/upcoming-releases.ics");
    expect(new Headers(init.headers).get("accept")).toBe("text/calendar");
  });

  it("forwards upstream 400 validation errors with private no-store caching", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: "Unsupported export scope. Use 'all', 'shortlist', or 'discover'.",
        }),
        {
          status: 400,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET({
      url: new URL("http://localhost/api/export/upcoming-releases?scope=invalid"),
    } as never);

    expect(response.status).toBe(400);
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    await expect(response.json()).resolves.toEqual({
      detail: "Unsupported export scope. Use 'all', 'shortlist', or 'discover'.",
      message: "Unsupported export scope. Use 'all', 'shortlist', or 'discover'.",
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
      url: new URL("http://localhost/api/export/upcoming-releases?scope=all"),
    } as never);
    expect(errorRes.status).toBe(502);
    expect(errorRes.headers.get("cache-control")).toBe("private, no-store");
    await expect(errorRes.json()).resolves.toEqual({
      detail: ENGINE_UNAVAILABLE_MESSAGE,
      message: ENGINE_UNAVAILABLE_MESSAGE,
    });

    const offlineRes = await GET({
      url: new URL("http://localhost/api/export/upcoming-releases?scope=all"),
    } as never);
    expect(offlineRes.status).toBe(503);
    expect(offlineRes.headers.get("cache-control")).toBe("private, no-store");
    await expect(offlineRes.json()).resolves.toEqual({
      detail: ENGINE_UNAVAILABLE_MESSAGE,
      message: ENGINE_UNAVAILABLE_MESSAGE,
    });
  });

  it("maps upstream 403 service_auth_mismatch to HTTP 503", async () => {
    const secret = ["calendar", "export", "secret"].join("-");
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
      url: new URL("http://localhost/api/export/upcoming-releases?scope=discover"),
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
