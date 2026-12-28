import { describe, expect, it } from "vitest";
import {
  isValidCompanionLinkUrl,
  MAX_COMPANION_LINK_NOTE_LENGTH,
  MAX_COMPANION_LINK_TITLE_LENGTH,
  MAX_COMPANION_LINK_URL_LENGTH,
  normalizeBookCompanionLink,
  normalizeBookCompanionLinks,
  parseBookCompanionLinkPatchPayload,
  parseBookCompanionLinkPayload,
} from "./book-companion-links.js";

describe("book-companion-links validation and normalization", () => {
  it("accepts valid http and https URLs", () => {
    expect(isValidCompanionLinkUrl("https://example.com/guide")).toBe(true);
    expect(isValidCompanionLinkUrl("http://example.org:8080/a?b=1#top")).toBe(
      true,
    );
    expect(isValidCompanionLinkUrl("  https://example.com/trimmed  ")).toBe(
      true,
    );
  });

  it("rejects non-http(s) schemes and malformed URLs", () => {
    for (const bad of [
      "",
      "   ",
      "javascript:alert(1)",
      "JAVASCRIPT:alert(1)",
      "data:text/html,<script>alert(1)</script>",
      "file:///etc/passwd",
      "ftp://example.com/book.pdf",
      "https://",
      "http:///missing-host",
      "https://example.com/has space",
      "example.com/no-scheme",
      null,
      123,
    ]) {
      expect(isValidCompanionLinkUrl(bad)).toBe(false);
    }
  });

  it("parses valid create payloads and trims whitespace", () => {
    const parsed = parseBookCompanionLinkPayload({
      title: "  Author   Interview ",
      url: "  https://example.com/interview  ",
      note: "  Great   discussion  ",
    });
    expect(parsed).toEqual({
      ok: true,
      value: {
        title: "Author Interview",
        url: "https://example.com/interview",
        note: "Great discussion",
      },
    });
  });

  it("rejects invalid create payloads and enforces length limits", () => {
    expect(
      parseBookCompanionLinkPayload({
        title: "XSS",
        url: "javascript:alert(1)",
      }).ok,
    ).toBe(false);
    expect(
      parseBookCompanionLinkPayload({
        title: "Data",
        url: "data:text/plain,hi",
      }).ok,
    ).toBe(false);
    expect(
      parseBookCompanionLinkPayload({
        title: "   ",
        url: "https://example.com/ok",
      }).ok,
    ).toBe(false);
    expect(
      parseBookCompanionLinkPayload({
        title: "t".repeat(MAX_COMPANION_LINK_TITLE_LENGTH + 1),
        url: "https://example.com/ok",
      }).ok,
    ).toBe(false);
    expect(
      parseBookCompanionLinkPayload({
        title: "Long URL",
        url: `https://example.com/${"a".repeat(MAX_COMPANION_LINK_URL_LENGTH)}`,
      }).ok,
    ).toBe(false);
    expect(
      parseBookCompanionLinkPayload({
        title: "Long note",
        url: "https://example.com/ok",
        note: "n".repeat(MAX_COMPANION_LINK_NOTE_LENGTH + 1),
      }).ok,
    ).toBe(false);
  });

  it("parses partial patch payloads and rejects empty or invalid patches", () => {
    expect(parseBookCompanionLinkPatchPayload({})).toEqual({
      ok: false,
      message: "Provide at least one field to update.",
    });
    expect(
      parseBookCompanionLinkPatchPayload({ title: "  New Title  " }),
    ).toEqual({
      ok: true,
      value: { title: "New Title" },
    });
    expect(
      parseBookCompanionLinkPatchPayload({ url: "javascript:void(0)" }).ok,
    ).toBe(false);
  });

  it("drops unsafe or malformed links during normalization", () => {
    const normalized = normalizeBookCompanionLinks([
      {
        id: 1,
        candidate_id: 10,
        read_id: null,
        title: "Reading Guide",
        url: "https://example.com/guide",
        note: "Helpful context",
      },
      {
        id: 2,
        candidate_id: 10,
        read_id: null,
        title: "Blocked",
        url: "javascript:alert(1)",
        note: "",
      },
      {
        id: 3,
        candidate_id: 10,
        read_id: null,
        title: "",
        url: "https://example.com/empty-title",
      },
    ]);
    expect(normalized).toHaveLength(1);
    expect(normalized[0]).toMatchObject({
      id: 1,
      candidate_id: 10,
      read_id: null,
      title: "Reading Guide",
      url: "https://example.com/guide",
      note: "Helpful context",
    });
    expect(normalizeBookCompanionLink(null)).toBeNull();
  });
});
