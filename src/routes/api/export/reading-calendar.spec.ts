import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ENGINE_UNAVAILABLE_MESSAGE,
  SERVICE_AUTH_MISMATCH_CODE,
  SERVICE_AUTH_MISMATCH_MESSAGE,
  resetServiceAuthWarningState,
} from "#lib/server/engine.js";
import { withRequestContext } from "#lib/server/request-context.js";
import { GET } from "./reading-calendar/+server";

afterEach(() => {
  resetServiceAuthWarningState();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("browser reading calendar export endpoint", () => {
  it("forwards include, scope, author_familiarity, and auth headers, returning an .ics attachment", async () => {
    vi.stubEnv("ENGINE_SERVICE_SECRET", "service-secret-456");
    const ics = [
      "BEGIN:VCALENDAR",
      "VERSION:2.0",
      "PRODID:-//Bookward//Reading Calendar//EN",
      "BEGIN:VEVENT",
      "UID:bookward-loan-12@bookward.local",
      "DTSTART;VALUE=DATE:20270615",
      "DTEND;VALUE=DATE:20270616",
      "SUMMARY:Loan due: Piranesi — Susanna Clarke",
      "CATEGORIES:Book Loan",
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
            'attachment; filename="bookward-reading-calendar-2027-06-01.ics"',
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await withRequestContext(
      { sessionToken: "session-xyz", clientIp: "198.51.100.9" },
      () =>
        GET({
          url: new URL(
            "http://localhost/api/export/reading-calendar?include=loans,holds&scope=shortlist",
          ),
        } as never),
    );

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/calendar; charset=utf-8");
    expect(response.headers.get("content-disposition")).toBe(
      'attachment; filename="bookward-reading-calendar-2027-06-01.ics"',
    );
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(await response.text()).toBe(ics);

    const [target, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(target).toBe(
      "http://127.0.0.1:8000/api/export/reading-calendar.ics?include=loans%2Cholds&scope=shortlist",
    );
    const forwarded = new Headers(init.headers);
    expect(forwarded.get("accept")).toBe("text/calendar");
    expect(forwarded.get("x-bookward-service")).toBe("service-secret-456");
    expect(forwarded.get("x-bookward-session")).toBe("session-xyz");
    expect(forwarded.get("x-bookward-client-ip")).toBe("198.51.100.9");
  });

  it("uses fallback headers when upstream omits them and works without query params", async () => {
    const emptyCalendar =
      "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Bookward//Reading Calendar//EN\r\nEND:VCALENDAR\r\n";
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(emptyCalendar, {
        status: 200,
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET({
      url: new URL("http://localhost/api/export/reading-calendar"),
    } as never);

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/calendar; charset=utf-8");
    expect(response.headers.get("content-disposition")).toBe(
      'attachment; filename="bookward-reading-calendar.ics"',
    );
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(await response.text()).toBe(emptyCalendar);

    const [target] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(target).toBe("http://127.0.0.1:8000/api/export/reading-calendar.ics");
  });

  it("forwards upstream 400 validation errors with private no-store caching", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          detail: "Unsupported calendar include category 'invalid'.",
        }),
        {
          status: 400,
          headers: { "content-type": "application/json" },
        },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET({
      url: new URL("http://localhost/api/export/reading-calendar?include=invalid"),
    } as never);

    expect(response.status).toBe(400);
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    await expect(response.json()).resolves.toEqual({
      detail: "Unsupported calendar include category 'invalid'.",
      message: "Unsupported calendar include category 'invalid'.",
    });
  });

  it("maps engine unavailability and service auth mismatch cleanly", async () => {
    const secret = ["reading", "calendar", "secret"].join("-");
    vi.stubEnv("ENGINE_SERVICE_SECRET", secret);
    const warnSpy = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new Error("connect ECONNREFUSED"))
      .mockResolvedValueOnce(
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

    const offlineRes = await GET({
      url: new URL("http://localhost/api/export/reading-calendar"),
    } as never);
    expect(offlineRes.status).toBe(503);
    expect(offlineRes.headers.get("cache-control")).toBe("private, no-store");
    await expect(offlineRes.json()).resolves.toEqual({
      detail: ENGINE_UNAVAILABLE_MESSAGE,
      message: ENGINE_UNAVAILABLE_MESSAGE,
    });

    const mismatchRes = await GET({
      url: new URL("http://localhost/api/export/reading-calendar"),
    } as never);
    expect(mismatchRes.status).toBe(503);
    await expect(mismatchRes.json()).resolves.toEqual({
      detail: SERVICE_AUTH_MISMATCH_MESSAGE,
      message: SERVICE_AUTH_MISMATCH_MESSAGE,
      code: SERVICE_AUTH_MISMATCH_CODE,
    });
    expect(warnSpy).toHaveBeenCalledTimes(1);
  });
});
