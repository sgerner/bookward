import { describe, expect, it } from "vitest";
import { formatSourceScanStatus, sourceScanTone } from "./source-health.js";

describe("source scan health formatting", () => {
  it("formats healthy scans and un-scanned sources", () => {
    expect(formatSourceScanStatus(null, null)).toBe("Not scanned yet");
    expect(formatSourceScanStatus("2026-04-12T10:30:00Z", "ok:14")).toBe(
      "Scanned Apr 12",
    );
    expect(sourceScanTone(null, null)).toBe("idle");
    expect(sourceScanTone("2026-04-12T10:30:00Z", "ok:14")).toBe("healthy");
  });

  it("preserves the last good scan date alongside hostname errors", () => {
    expect(
      formatSourceScanStatus(
        "2026-04-12T10:30:00Z",
        "error:Client error '404 Not Found' for url 'https://books.example.test/feed'",
      ),
    ).toBe(
      "Last good scan Apr 12 · Needs attention: Client error '404 Not Found' for url 'https://books.example.test/feed'",
    );
    expect(formatSourceScanStatus(null, "error:Host could not be resolved")).toBe(
      "Needs attention: Host could not be resolved",
    );
    expect(
      sourceScanTone("2026-04-12T10:30:00Z", "error:Host could not be resolved"),
    ).toBe("error");
  });

  it("renders distinct warnings instead of Scanned on empty:0 and filtered:0", () => {
    const emptyWithGood = formatSourceScanStatus("2026-04-12T10:30:00Z", "empty:0");
    const filteredWithGood = formatSourceScanStatus(
      "2026-04-12T10:30:00Z",
      "filtered:0",
    );
    expect(emptyWithGood).toBe(
      "Last good scan Apr 12 · Warning: upstream feed returned 0 books (existing candidates kept)",
    );
    expect(filteredWithGood).toBe(
      "Last good scan Apr 12 · Warning: 0 books matched genre filters (existing candidates kept)",
    );
    expect(emptyWithGood).not.toBe(filteredWithGood);
    expect(emptyWithGood.startsWith("Scanned")).toBe(false);
    expect(filteredWithGood.startsWith("Scanned")).toBe(false);
    expect(formatSourceScanStatus(null, "empty:0")).toBe(
      "Warning: upstream feed returned 0 books (existing candidates kept)",
    );
    expect(formatSourceScanStatus(null, "filtered:0")).toBe(
      "Warning: 0 books matched genre filters (existing candidates kept)",
    );
    expect(sourceScanTone("2026-04-12T10:30:00Z", "empty:0")).toBe("warning");
    expect(sourceScanTone("2026-04-12T10:30:00Z", "filtered:0")).toBe("warning");
  });

  it("displays Scanning… with idle tone while a tracked source scan is active", () => {
    expect(formatSourceScanStatus(null, null, { scanning: true })).toBe("Scanning…");
    expect(
      formatSourceScanStatus("2026-04-12T10:30:00Z", "error:Host could not be resolved", {
        scanning: true,
      }),
    ).toBe("Scanning…");
    expect(sourceScanTone(null, null, { scanning: true })).toBe("idle");
    expect(
      sourceScanTone("2026-04-12T10:30:00Z", "error:Host could not be resolved", {
        scanning: true,
      }),
    ).toBe("idle");
  });

  it("sanitizes leaked paths, stack traces, and URL credentials in source error statuses", () => {
    expect(
      formatSourceScanStatus(
        null,
        "error:sqlite3.OperationalError at /var/lib/bookward/afterword.db",
      ),
    ).toBe("Needs attention: The request could not be completed.");

    const redactedUrl = formatSourceScanStatus(
      null,
      "error:Client error '401 Unauthorized' for url 'https://reader:secretpass@feeds.example.test/rss'",
    );
    expect(redactedUrl).not.toContain("secretpass");
    expect(redactedUrl).toContain("https://[redacted]@feeds.example.test/rss");
  });

  it("renders a warning tone and message when post-audit sync marks a source unverified:0", () => {
    const dated = formatSourceScanStatus("2026-04-12T10:30:00Z", "unverified:0");
    const undated = formatSourceScanStatus(null, "unverified:0");

    expect(dated).toBe(
      "Scanned Apr 12 · Warning: 0 books passed catalog verification",
    );
    expect(undated).toBe("Warning: 0 books passed catalog verification");
    expect(sourceScanTone("2026-04-12T10:30:00Z", "unverified:0")).toBe(
      "warning",
    );
    expect(sourceScanTone(null, "unverified:0")).toBe("warning");
  });

  it("formats deferred:N outage scans with contextual retry copy instead of unverified warnings", () => {
    expect(formatSourceScanStatus("2026-04-12T10:30:00Z", "deferred:3")).toBe(
      "Scanned Apr 12 · Catalog verification deferred (3 books queued for retry)",
    );
    expect(formatSourceScanStatus("2026-04-12T10:30:00Z", "deferred:1")).toBe(
      "Scanned Apr 12 · Catalog verification deferred (1 book queued for retry)",
    );
    expect(formatSourceScanStatus(null, "deferred:0")).toBe(
      "Catalog verification deferred",
    );
    expect(formatSourceScanStatus("2026-04-12T10:30:00Z", "deferred:3")).not.toContain(
      "0 books passed catalog verification",
    );
    expect(sourceScanTone("2026-04-12T10:30:00Z", "deferred:3")).toBe("warning");
    expect(sourceScanTone(null, "deferred:1")).toBe("warning");
    expect(
      formatSourceScanStatus("2026-04-12T10:30:00Z", "deferred:3", {
        scanning: true,
      }),
    ).toBe("Scanning…");
  });
});
