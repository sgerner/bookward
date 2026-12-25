import { describe, expect, it } from "vitest";
import {
  MAX_COVER_URL_LENGTH,
  normalizeCoverUrl,
  parseCoverUrlPayload,
  validateCoverUrlInput,
} from "./cover-url";

describe("cover-url validation", () => {
  it("accepts public HTTPS URLs and clears blank or null inputs", () => {
    expect(validateCoverUrlInput(null)).toEqual({ ok: true, value: null });
    expect(validateCoverUrlInput("")).toEqual({ ok: true, value: null });
    expect(validateCoverUrlInput("   ")).toEqual({ ok: true, value: null });
    expect(
      validateCoverUrlInput(
        "  https://covers.openlibrary.org/b/id/12345-L.jpg  ",
      ),
    ).toEqual({
      ok: true,
      value: "https://covers.openlibrary.org/b/id/12345-L.jpg",
    });
    expect(
      normalizeCoverUrl("https://images.example.org/cover.webp"),
    ).toBe("https://images.example.org/cover.webp");
  });

  it("rejects non-HTTPS, credentials, localhost, internal hosts, raw IPs, and oversized URLs", () => {
    const invalid = [
      "http://covers.openlibrary.org/b/id/1-L.jpg",
      "javascript:alert(1)",
      "data:image/png;base64,AAAA",
      "https://user:pass@cdn.example.org/cover.jpg",
      "https://@cdn.example.org/cover.jpg",
      "https://localhost/cover.jpg",
      "https://engine.local/cover.jpg",
      "https://printer.internal/cover.jpg",
      "https://intranet/cover.jpg",
      "https://127.0.0.1/cover.jpg",
      "https://169.254.169.254/latest/meta-data",
      "https://[::1]/cover.jpg",
      `https://cdn.example.org/${"a".repeat(MAX_COVER_URL_LENGTH)}`,
    ];

    for (const candidate of invalid) {
      const result = validateCoverUrlInput(candidate);
      expect(result.ok, `expected invalid: ${candidate}`).toBe(false);
    }
  });

  it("rejects non-string payloads via parseCoverUrlPayload", () => {
    expect(parseCoverUrlPayload(123).ok).toBe(false);
    expect(parseCoverUrlPayload({ url: "https://example.org/a.jpg" }).ok).toBe(
      false,
    );
    expect(parseCoverUrlPayload(undefined)).toEqual({ ok: true, value: null });
  });
});
