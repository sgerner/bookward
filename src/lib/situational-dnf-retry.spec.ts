import { describe, expect, it } from "vitest";
import { isBookDeferred } from "./deferrals.js";
import {
  MAX_DNF_STOPPED_AT_LENGTH,
  normalizeDnfStoppedAt,
} from "./dnf-reasons.js";
import { applyBookStatusDeltas } from "./page-state.js";

describe("normalizeDnfStoppedAt", () => {
  it("trims and collapses whitespace, returning null for blank inputs", () => {
    expect(normalizeDnfStoppedAt("  Chapter   8  ")).toBe("Chapter 8");
    expect(normalizeDnfStoppedAt("   ")).toBeNull();
    expect(normalizeDnfStoppedAt(null)).toBeNull();
    expect(normalizeDnfStoppedAt(undefined)).toBeNull();
  });

  it("caps stored stopping notes at MAX_DNF_STOPPED_AT_LENGTH", () => {
    const longText = "a".repeat(MAX_DNF_STOPPED_AT_LENGTH + 25);
    expect(normalizeDnfStoppedAt(longText)?.length).toBe(MAX_DNF_STOPPED_AT_LENGTH);
  });
});

describe("isBookDeferred", () => {
  it("treats scheduled situational DNF books as deferred and unscheduled DNFs as archived", () => {
    expect(
      isBookDeferred({ status: "dnf", defer_until: "2027-02-01" }),
    ).toBe(true);
    expect(isBookDeferred({ status: "dnf", defer_until: null })).toBe(false);
    expect(isBookDeferred({ status: "dnf" })).toBe(false);
    expect(isBookDeferred({ status: "maybe_later", defer_until: "2027-02-01" })).toBe(
      true,
    );
    expect(isBookDeferred({ status: "saved", series_held: true })).toBe(true);
  });
});

describe("applyBookStatusDeltas for situational DNF", () => {
  const baseBook = {
    id: 42,
    status: "saved",
    score: 85,
    dnf_reason: null as "loan_expired" | null,
    affects_taste: null as boolean | null,
    dnf_stopped_at: null as string | null,
    defer_until: null as string | null,
    defer_reason: null as "date" | null,
    defer_return_status: null as "saved" | null,
  };

  it("preserves deferral fields and dnf_stopped_at on situational DNF and retains dnf_stopped_at on wake", () => {
    const paused = applyBookStatusDeltas(
      {
        serverBooks: [],
        serverShortlistBooks: [baseBook],
        digestReviewBooks: [],
        serverDecisions: [],
        additionalDiscoverBooks: [],
        filteredDiscoverBooks: [],
        additionalDecisionBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
      },
      [
        {
          id: 42,
          status: "dnf",
          dnf_reason: "loan_expired",
          affects_taste: false,
          dnf_stopped_at: "Chapter 8",
          defer_until: "2027-02-15",
          defer_reason: "date",
          defer_return_status: "saved",
        },
      ],
      {
        queriedDecisionApiStatus: "waiting",
        hasLoadedQueriedDecisions: true,
      },
    );

    expect(paused.serverShortlistBooks?.[0]?.status).toBe("dnf");
    expect(paused.queriedDecisionBooks).toHaveLength(1);
    expect(paused.serverDecisions).toHaveLength(1);
    expect(paused.serverDecisions[0]).toMatchObject({
      id: 42,
      status: "dnf",
      dnf_reason: "loan_expired",
      affects_taste: false,
      dnf_stopped_at: "Chapter 8",
      defer_until: "2027-02-15",
      defer_reason: "date",
      defer_return_status: "saved",
    });

    // Waking back to saved clears defer_* and dnf_reason/affects_taste, while keeping dnf_stopped_at
    const woken = applyBookStatusDeltas(
      {
        serverBooks: [],
        serverShortlistBooks: [],
        digestReviewBooks: [],
        serverDecisions: paused.serverDecisions,
        additionalDiscoverBooks: [],
        filteredDiscoverBooks: [],
        additionalDecisionBooks: [],
        queriedDecisionBooks: [],
        detachedBooks: new Map(),
      },
      [
        {
          id: 42,
          status: "saved",
          defer_until: null,
          defer_reason: null,
          defer_return_status: null,
        },
      ],
    );

    expect(woken.serverShortlistBooks).toHaveLength(1);
    expect(woken.serverShortlistBooks?.[0]).toMatchObject({
      id: 42,
      status: "saved",
      dnf_reason: null,
      affects_taste: null,
      dnf_stopped_at: "Chapter 8",
      defer_until: null,
      defer_reason: null,
      defer_return_status: null,
    });
  });
});
