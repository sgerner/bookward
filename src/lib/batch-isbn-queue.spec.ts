import { describe, expect, it } from "vitest";
import {
  BATCH_ISBN_RESOLVE_CONCURRENCY,
  createBoundedConcurrencyQueue,
  normalizeBookBatchIsbn,
  parseBatchIsbnInput,
  parseBatchTagsInput,
} from "./batch-isbn-queue.js";

describe("normalizeBookBatchIsbn", () => {
  it("normalizes valid ISBN-10 and ISBN-13 inputs with optional prefixes and hyphens", () => {
    // Dune ISBN-10: 0441172717 -> ISBN-13: 9780441172719
    expect(normalizeBookBatchIsbn("0441172717")).toBe("9780441172719");
    expect(normalizeBookBatchIsbn("ISBN-10: 0-441-17271-7")).toBe("9780441172719");
    expect(normalizeBookBatchIsbn("978-0-441-17271-9")).toBe("9780441172719");
    expect(normalizeBookBatchIsbn("ISBN 979-10-323-0569-0")).toBe("9791032305690");
  });

  it("rejects invalid checksums, non-book EAN-13 prefixes, and garbage text", () => {
    expect(normalizeBookBatchIsbn("9780441172710")).toBe("");
    expect(normalizeBookBatchIsbn("0441172718")).toBe("");
    expect(normalizeBookBatchIsbn("4006381333931")).toBe("");
    expect(normalizeBookBatchIsbn("Dune by Frank Herbert")).toBe("");
    expect(normalizeBookBatchIsbn("")).toBe("");
  });
});

describe("parseBatchIsbnInput", () => {
  it("parses mixed ISBN-10, ISBN-13, duplicates, and invalid lines", () => {
    const existing = new Set(["9780316769488"]);
    const raw = [
      "0441172717", // valid ISBN-10 -> 9780441172719
      "978-0-441-17271-9", // duplicate of above
      "9780316769488", // duplicate of existing queue item
      "979-10-323-0569-0", // valid 979 ISBN-13
      "9780441172710", // bad checksum
      "not an isbn",
      "4006381333931", // retail EAN-13, not 978/979
    ].join("\n");

    const parsed = parseBatchIsbnInput(raw, existing);
    expect(parsed.accepted).toEqual([
      { isbn: "9780441172719", raw: "0441172717" },
      { isbn: "9791032305690", raw: "979-10-323-0569-0" },
    ]);
    expect(parsed.duplicates).toEqual(["9780441172719", "9780316769488"]);
    expect(parsed.invalid.map((entry) => entry.raw)).toEqual([
      "9780441172710",
      "not an isbn",
      "4006381333931",
    ]);
    expect(parsed.truncated).toBe(0);
  });

  it("enforces maxQueueSize without dropping existing items", () => {
    const existing = new Set(["9780441172719"]);
    const parsed = parseBatchIsbnInput(
      "9791032305690\n9780316769488",
      existing,
      2,
    );
    expect(parsed.accepted).toHaveLength(1);
    expect(parsed.accepted[0]?.isbn).toBe("9791032305690");
    expect(parsed.truncated).toBe(1);
  });
});

describe("parseBatchTagsInput", () => {
  it("normalizes and deduplicates comma-separated personal tags", () => {
    expect(parseBatchTagsInput(" Sci-Fi , favorites, sci-fi ,  signed copy ")).toEqual([
      "Sci-Fi",
      "favorites",
      "signed copy",
    ]);
    expect(parseBatchTagsInput("   ")).toEqual([]);
  });
});

describe("createBoundedConcurrencyQueue", () => {
  it("never exceeds BATCH_ISBN_RESOLVE_CONCURRENCY (3) concurrent tasks", async () => {
    const pool = createBoundedConcurrencyQueue(10); // intentionally pass > 3 to verify hard cap
    let inFlight = 0;
    let peakInFlight = 0;

    const tasks = Array.from({ length: 10 }, (_, index) =>
      pool.enqueue(async () => {
        inFlight += 1;
        peakInFlight = Math.max(peakInFlight, inFlight);
        await new Promise((resolve) => setTimeout(resolve, 15));
        inFlight -= 1;
        return index * 2;
      }),
    );

    const results = await Promise.all(tasks);
    expect(peakInFlight).toBe(BATCH_ISBN_RESOLVE_CONCURRENCY);
    expect(results).toEqual([0, 2, 4, 6, 8, 10, 12, 14, 16, 18]);
  });
});
