import { describe, expect, it } from "vitest";
import {
  checkLibrarrHostGuidance,
  formatLibrarrHandoffSummary,
  normalizedLibrarrEndpointKey,
} from "./librarr.js";
import { librarrResultIdentity } from "./librarr-stream.js";

describe("Librarr endpoint normalization and host guidance", () => {
  it("normalizes canonical origins and paths while rejecting query/hash/credentials", () => {
    expect(normalizedLibrarrEndpointKey("http://librarr:5050")).toBe(
      "http://librarr:5050",
    );
    expect(normalizedLibrarrEndpointKey("http://LIBRARR.:5050/")).toBe(
      "http://librarr:5050",
    );
    expect(normalizedLibrarrEndpointKey("https://books.example:443/librarr/")).toBe(
      normalizedLibrarrEndpointKey("https://books.example/librarr"),
    );
    expect(normalizedLibrarrEndpointKey("http://user:pass@librarr:5050")).toBeNull();
    expect(normalizedLibrarrEndpointKey("http://librarr:5050/?q=1")).toBeNull();
    expect(normalizedLibrarrEndpointKey("http://librarr:5050/#frag")).toBeNull();
  });

  it("warns on non-default private or LAN hosts and cites LIBRARR_ALLOWED_HOSTS", () => {
    expect(checkLibrarrHostGuidance("http://librarr:5050")).toEqual({
      reason: "default_allowlisted_host",
      warningMessage: null,
    });
    expect(checkLibrarrHostGuidance("https://librarr.example.com")).toEqual({
      reason: "public_internet_target",
      warningMessage: null,
    });
    const lan = checkLibrarrHostGuidance("http://192.168.1.42:5050");
    expect(lan.reason).toBe("unallowlisted_local_or_private_host");
    expect(lan.warningMessage).toContain("LIBRARR_ALLOWED_HOSTS");
    expect(lan.warningMessage).toContain("192.168.1.42");

    const localDomain = checkLibrarrHostGuidance("http://media.local:5050");
    expect(localDomain.reason).toBe("unallowlisted_local_or_private_host");
    expect(localDomain.warningMessage).toContain("AFTERWORD_LIBRARR_ALLOWED_HOSTS");
  });

  it("formats persistent handoff summaries and normalized result identities", () => {
    expect(
      formatLibrarrHandoffSummary({
        media_type: "audiobook",
        handoff_kind: "wishlist",
        result_identity: "",
        result_title: "Children of Time",
        updated_at: "2026-12-07 18:00:00",
      }),
    ).toContain("Audiobook waitlisted");
    expect(
      formatLibrarrHandoffSummary({
        media_type: "ebook",
        handoff_kind: "download",
        result_identity: "ebook:ed-epub-1",
        result_title: "Children of Time (EPUB)",
        updated_at: "2026-12-07 18:00:00",
      }),
    ).toContain("Ebook downloaded");
    expect(
      librarrResultIdentity(
        { id: "ED-EPUB-1", title: "Children of Time", author: "Adrian Tchaikovsky" },
        "ebook",
      ),
    ).toBe("ebook:ed-epub-1");
  });
});
