import { describe, expect, it } from "vitest";
import {
  formatSourceFilterStatus,
  formatSourceScanStatus,
  isOneTimeSourceCompleted,
  matchesSourceSearch,
  matchesSourceStatusFilter,
  normalizeSourceSearchQuery,
  sortSourcesForTriage,
  sourceNeedsAttention,
  sourceScanTone,
} from "./source-health.js";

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

  it("classifies one-time source completion with deferred:* always incomplete", () => {
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: "2026-04-12T10:30:00Z",
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "deferred:2",
      }),
    ).toBe(false);
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: "2026-04-12T10:30:00Z",
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "deferred:0",
      }),
    ).toBe(false);
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: null,
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "deferred:1",
      }),
    ).toBe(false);

    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: "2026-04-12T10:30:00Z",
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "ok:5",
      }),
    ).toBe(true);
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: null,
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "empty:0",
      }),
    ).toBe(true);
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: null,
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "filtered:0",
      }),
    ).toBe(true);
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: null,
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "unverified:0",
      }),
    ).toBe(true);

    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: null,
        last_attempted_at: "2026-04-12T10:30:00Z",
        last_status: "error:Timeout",
      }),
    ).toBe(false);
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: null,
        last_attempted_at: null,
        last_status: null,
      }),
    ).toBe(false);
    expect(
      isOneTimeSourceCompleted({
        last_scanned_at: null,
        last_attempted_at: null,
        last_status: "filtered:0",
      }),
    ).toBe(false);
  });
});

describe("source triage search, status filters, sorting, and live status", () => {
  it("normalizes search queries and matches source labels and non-pasted URLs", () => {
    expect(normalizeSourceSearchQuery("  Ｓｃｉ-Ｆｉ   RSS  ")).toBe("sci-fi rss");

    const webSource = {
      label: "Reactor Magazine",
      url: "https://reactor.example/books/feed.xml",
      kind: "web",
    };
    const pastedSource = {
      label: "NYT Notable Books 2026",
      url: "pasted://42",
      kind: "pasted",
    };

    expect(matchesSourceSearch(webSource, "")).toBe(true);
    expect(matchesSourceSearch(webSource, "REACTOR")).toBe(true);
    expect(matchesSourceSearch(webSource, "books/feed.xml")).toBe(true);
    expect(matchesSourceSearch(webSource, "locus")).toBe(false);
    expect(matchesSourceSearch(pastedSource, "notable")).toBe(true);
    expect(matchesSourceSearch(pastedSource, "pasted://")).toBe(false);
  });

  it("classifies active error and warning sources under Needs attention while keeping paused feeds distinct", () => {
    expect(sourceNeedsAttention("2026-10-12T10:00:00Z", "error:Timeout")).toBe(true);
    expect(sourceNeedsAttention("2026-10-12T10:00:00Z", "empty:0")).toBe(true);
    expect(sourceNeedsAttention("2026-10-12T10:00:00Z", "filtered:0")).toBe(true);
    expect(sourceNeedsAttention("2026-10-12T10:00:00Z", "unverified:0")).toBe(true);
    expect(sourceNeedsAttention("2026-10-12T10:00:00Z", "ok:12")).toBe(false);
    expect(sourceNeedsAttention(null, null)).toBe(false);

    expect(
      matchesSourceStatusFilter(
        { enabled: true, lastScannedAt: null, lastStatus: "error:404" },
        "needs_attention",
      ),
    ).toBe(true);
    expect(
      matchesSourceStatusFilter(
        { enabled: false, lastScannedAt: null, lastStatus: "error:404" },
        "needs_attention",
      ),
    ).toBe(false);
    expect(
      matchesSourceStatusFilter(
        { enabled: false, lastScannedAt: null, lastStatus: "error:404" },
        "paused",
      ),
    ).toBe(true);
    expect(
      matchesSourceStatusFilter(
        { enabled: true, lastScannedAt: null, lastStatus: null },
        "active",
      ),
    ).toBe(true);
  });

  it("sorts failing and warning active sources above healthy/idle feeds and places paused feeds last", () => {
    const items = [
      { id: 1, label: "Paused Beta", enabled: 0, last_scanned_at: null, last_status: "error:Timeout" },
      { id: 2, label: "Healthy Zebra", enabled: 1, last_scanned_at: "2026-10-12T10:00:00Z", last_status: "ok:5" },
      { id: 3, label: "Warning Empty", enabled: 1, last_scanned_at: "2026-10-12T10:00:00Z", last_status: "empty:0" },
      { id: 4, label: "Idle Alpha", enabled: 1, last_scanned_at: null, last_status: null },
      { id: 5, label: "Error Gamma", enabled: 1, last_scanned_at: null, last_status: "error:500" },
      { id: 6, label: "Error Alpha", enabled: 1, last_scanned_at: null, last_status: "error:404" },
      { id: 7, label: "Paused Alpha", enabled: 0, last_scanned_at: "2026-10-01T10:00:00Z", last_status: "ok:3" },
    ];

    const sorted = sortSourcesForTriage(items, (item) => item.enabled === 1);
    expect(sorted.map((item) => item.label)).toEqual([
      "Error Alpha",
      "Error Gamma",
      "Warning Empty",
      "Healthy Zebra",
      "Idle Alpha",
      "Paused Alpha",
      "Paused Beta",
    ]);
  });

  it("formats live filter announcements accurately across unfiltered and filtered states", () => {
    expect(
      formatSourceFilterStatus({
        matchedCount: 0,
        totalCount: 0,
        panelNoun: "one-time import",
        hasActiveFilter: false,
      }),
    ).toBe("No one-time imports yet.");
    expect(
      formatSourceFilterStatus({
        matchedCount: 3,
        totalCount: 3,
        panelNoun: "permanent source",
        hasActiveFilter: false,
      }),
    ).toBe("Showing all 3 permanent sources.");
    expect(
      formatSourceFilterStatus({
        matchedCount: 0,
        totalCount: 4,
        panelNoun: "permanent source",
        hasActiveFilter: true,
      }),
    ).toBe("No permanent sources match these filters.");
    expect(
      formatSourceFilterStatus({
        matchedCount: 1,
        totalCount: 4,
        panelNoun: "permanent source",
        hasActiveFilter: true,
      }),
    ).toBe("1 of 4 permanent sources matches these filters.");
    expect(
      formatSourceFilterStatus({
        matchedCount: 2,
        totalCount: 4,
        panelNoun: "permanent source",
        hasActiveFilter: true,
      }),
    ).toBe("2 of 4 permanent sources match these filters.");
  });
});
