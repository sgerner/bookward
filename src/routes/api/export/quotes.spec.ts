import { afterEach, describe, expect, it, vi } from "vitest";
import {
  ENGINE_UNAVAILABLE_MESSAGE,
  SERVICE_AUTH_MISMATCH_CODE,
  SERVICE_AUTH_MISMATCH_MESSAGE,
  resetServiceAuthWarningState,
} from "#lib/server/engine.js";
import { withRequestContext } from "#lib/server/request-context.js";
import { MAX_BOOK_QUOTE_TAG_LENGTH } from "#lib/reading-history-quotes.js";
import { GET } from "./quotes/+server";

afterEach(() => {
  resetServiceAuthWarningState();
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

describe("browser quote export endpoint", () => {
  it("forwards format=markdown and active filters with session/service headers", async () => {
    vi.stubEnv("ENGINE_SERVICE_SECRET", "service-secret-123");
    const markdown = "# Bookward Quotes\n\n## Piranesi — Susanna Clarke\n\n> The Beauty of the House is immeasurable.\n";
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(markdown, {
        status: 200,
        headers: {
          "content-type": "text/markdown; charset=utf-8",
          "content-disposition":
            'attachment; filename="bookward-quotes-wonder-2026-07-15.md"',
        },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await withRequestContext(
      { sessionToken: "session-abc", clientIp: "198.51.100.7" },
      () =>
        GET({
          url: new URL(
            "http://localhost/api/export/quotes?format=markdown&q=house&tag=%20Wonder%20&review_state=active&read_id=7",
          ),
        } as never),
    );

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe(
      "text/markdown; charset=utf-8",
    );
    expect(response.headers.get("content-disposition")).toBe(
      'attachment; filename="bookward-quotes-wonder-2026-07-15.md"',
    );
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(await response.text()).toBe(markdown);

    const [target, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(target).toBe(
      "http://127.0.0.1:8000/api/export/quotes?format=markdown&q=house&read_id=7&tag=wonder&review_state=active",
    );
    const forwarded = new Headers(init.headers);
    expect(forwarded.get("accept")).toBe("text/markdown");
    expect(forwarded.get("x-bookward-service")).toBe("service-secret-123");
    expect(forwarded.get("x-bookward-session")).toBe("session-abc");
    expect(forwarded.get("x-bookward-client-ip")).toBe("198.51.100.7");
  });

  it("forwards format=csv with Accept: text/csv and uses fallback headers if omitted", async () => {
    const csv = "Book Title,Book Author,Quote,Note,Location,Tags,Review State,Created At\r\n";
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(new TextEncoder().encode(csv), {
        status: 200,
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const response = await GET({
      url: new URL("http://localhost/api/export/quotes?format=csv"),
    } as never);

    expect(response.status).toBe(200);
    expect(response.headers.get("content-type")).toBe("text/csv; charset=utf-8");
    expect(response.headers.get("content-disposition")).toBe(
      'attachment; filename="bookward-quotes.csv"',
    );
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    expect(await response.text()).toBe(csv);

    const [target, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(target).toBe("http://127.0.0.1:8000/api/export/quotes?format=csv");
    expect(new Headers(init.headers).get("accept")).toBe("text/csv");
  });

  it("returns 400 without calling the engine for invalid format, read_id, tag, or review_state", async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    const oversizedTag = "a".repeat(MAX_BOOK_QUOTE_TAG_LENGTH + 1);

    for (const query of [
      "format=xml",
      "format=json",
      "format=markdown&read_id=0",
      "format=markdown&read_id=-3",
      "format=markdown&read_id=abc",
      "format=csv&review_state=bogus",
      `format=csv&tag=${oversizedTag}`,
    ]) {
      const response = await GET({
        url: new URL(`http://localhost/api/export/quotes?${query}`),
      } as never);
      expect(response.status).toBe(400);
      expect(response.headers.get("cache-control")).toBe("private, no-store");
      const payload = (await response.json()) as {
        detail?: string;
        message?: string;
      };
      expect(payload.message).toBeTruthy();
      expect(payload.detail).toBe(payload.message);
    }

    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("maps engine errors and service auth mismatch cleanly", async () => {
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

    const authResp = await GET({
      url: new URL("http://localhost/api/export/quotes?format=markdown"),
    } as never);
    expect(authResp.status).toBe(503);
    expect(await authResp.json()).toEqual({
      detail: SERVICE_AUTH_MISMATCH_MESSAGE,
      message: SERVICE_AUTH_MISMATCH_MESSAGE,
      code: SERVICE_AUTH_MISMATCH_CODE,
    });
    expect(warnSpy).toHaveBeenCalledTimes(1);

    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("connect ECONNREFUSED")));
    const offlineResp = await GET({
      url: new URL("http://localhost/api/export/quotes?format=csv"),
    } as never);
    expect(offlineResp.status).toBe(503);
    expect(await offlineResp.json()).toEqual({
      detail: ENGINE_UNAVAILABLE_MESSAGE,
      message: ENGINE_UNAVAILABLE_MESSAGE,
    });
  });
});
