import { describe, expect, it } from "vitest";
import {
  DEFAULT_API_TOKEN_EXPIRATION,
  DEFAULT_API_TOKEN_SCOPE,
  fallbackExpiresAtForPreset,
  formatApiTokenTimestamp,
  isApiTokenExpired,
  parseApiTokenTimestamp,
  utcDateInputOffset,
  validateCustomApiTokenDate,
} from "./api-tokens.js";

describe("api-tokens helpers", () => {
  const fixedNow = new Date("2026-12-06T15:30:00Z");

  it("defaults new personal API tokens to read-only scope and 90-day expiration", () => {
    expect(DEFAULT_API_TOKEN_SCOPE).toBe("read");
    expect(DEFAULT_API_TOKEN_EXPIRATION).toBe("90d");
  });

  it("parses and formats ISO and SQLite UTC timestamps into human-readable UTC strings", () => {
    expect(parseApiTokenTimestamp("2026-11-28 08:05:00")?.toISOString()).toBe(
      "2026-11-28T08:05:00.000Z",
    );
    expect(parseApiTokenTimestamp("2026-11-28T08:05:00")?.toISOString()).toBe(
      "2026-11-28T08:05:00.000Z",
    );
    expect(formatApiTokenTimestamp("2026-11-28T08:05:00+00:00")).toBe(
      "Nov 28, 2026, 8:05 AM UTC",
    );
    expect(formatApiTokenTimestamp("2026-11-28 08:05:00")).toBe(
      "Nov 28, 2026, 8:05 AM UTC",
    );
    expect(formatApiTokenTimestamp("not-a-timestamp")).toBe("not-a-timestamp");
  });

  it("evaluates whether an API token expiration timestamp has elapsed", () => {
    expect(isApiTokenExpired(null, fixedNow)).toBe(false);
    expect(isApiTokenExpired(undefined, fixedNow)).toBe(false);
    expect(isApiTokenExpired("2026-12-06T15:31:00Z", fixedNow)).toBe(false);
    expect(isApiTokenExpired("2026-12-06T15:30:00Z", fixedNow)).toBe(true);
    expect(isApiTokenExpired("2026-12-06 14:00:00", fixedNow)).toBe(true);
  });

  it("computes UTC date-picker bounds and validates custom dates within 1 to 366 days", () => {
    expect(utcDateInputOffset(1, fixedNow)).toBe("2026-12-07");
    expect(utcDateInputOffset(366, fixedNow)).toBe("2027-12-07");

    expect(validateCustomApiTokenDate("", fixedNow).ok).toBe(false);
    expect(validateCustomApiTokenDate("2026-12-06", fixedNow).ok).toBe(false);
    expect(validateCustomApiTokenDate("2026-12-05", fixedNow).ok).toBe(false);
    expect(validateCustomApiTokenDate("2027-12-08", fixedNow).ok).toBe(false);
    expect(validateCustomApiTokenDate("2027-02-29", fixedNow).ok).toBe(false);

    const minValid = validateCustomApiTokenDate("2026-12-07", fixedNow);
    expect(minValid).toEqual({
      ok: true,
      value: "2026-12-07",
      expiresAtUtc: "2026-12-07T23:59:59+00:00",
    });

    const maxValid = validateCustomApiTokenDate("2027-12-07", fixedNow);
    expect(maxValid).toEqual({
      ok: true,
      value: "2027-12-07",
      expiresAtUtc: "2027-12-07T23:59:59+00:00",
    });
  });

  it("computes fallback UTC expiration timestamps for presets and never-expiring tokens", () => {
    expect(fallbackExpiresAtForPreset("7d", null, fixedNow)).toBe(
      "2026-12-13T15:30:00+00:00",
    );
    expect(fallbackExpiresAtForPreset("90d", null, fixedNow)).toBe(
      "2027-03-06T15:30:00+00:00",
    );
    expect(fallbackExpiresAtForPreset("never", null, fixedNow)).toBeNull();
    expect(
      fallbackExpiresAtForPreset("custom", "2027-01-10T23:59:59+00:00", fixedNow),
    ).toBe("2027-01-10T23:59:59+00:00");
  });
});
