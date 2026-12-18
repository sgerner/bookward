import { describe, expect, it } from "vitest";
import {
  canonicalContentWarningKey,
  extractContentWarningEntry,
  matchedContentWarnings,
  normalizeContentWarningMode,
  parseContentWarningsPayload,
  MAX_CONTENT_WARNINGS_NOTE_LENGTH,
} from "./content-warnings";

describe("content-warnings helpers", () => {
  it("normalizes keys, display names, and mode safely", () => {
    expect(canonicalContentWarningKey("  Animal   Harm  ")).toBe("animal harm");
    expect(extractContentWarningEntry("  Medical   Trauma  ")).toEqual({
      key: "medical trauma",
      name: "Medical Trauma",
    });
    expect(extractContentWarningEntry("  ,,,  ")).toBeNull();
    expect(normalizeContentWarningMode("hide")).toBe("hide");
    expect(normalizeContentWarningMode("HIDE")).toBe("hide");
    expect(normalizeContentWarningMode("flag")).toBe("flag");
    expect(normalizeContentWarningMode("unknown")).toBe("flag");
  });

  it("matches personal terms case-insensitively with word boundaries", () => {
    const terms = [
      { key: "war", name: "War" },
      { key: "animal harm", name: "Animal harm" },
      { key: "medical trauma", name: "Medical trauma" },
    ];

    // No substring false positives
    expect(
      matchedContentWarnings(
        {
          synopsis: "An award-winning novel moving forward into a bright future.",
          genres: ["Science Fiction", "Awards"],
          content_warnings: null,
        },
        terms,
      ),
    ).toEqual([]);

    // Matches mixed case and extra whitespace across synopsis, genres, and note
    expect(
      matchedContentWarnings(
        {
          synopsis: "A gripping story about   ANIMAL\n  HARM  during a cold winter.",
          genres: ["Medical Trauma"],
          content_warnings: "Brief war scene in chapter 2.",
        },
        terms,
      ),
    ).toEqual(["War", "Animal harm", "Medical trauma"]);
  });

  it("validates content_warnings note payloads", () => {
    expect(parseContentWarningsPayload(null)).toEqual({ ok: true, value: null });
    expect(parseContentWarningsPayload("   ")).toEqual({ ok: true, value: null });
    expect(parseContentWarningsPayload("  grief\r\nloss  ")).toEqual({
      ok: true,
      value: "grief\nloss",
    });
    expect(parseContentWarningsPayload(123).ok).toBe(false);
    expect(
      parseContentWarningsPayload("x".repeat(MAX_CONTENT_WARNINGS_NOTE_LENGTH + 1)).ok,
    ).toBe(false);
  });
});
