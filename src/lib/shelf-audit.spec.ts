import { describe, expect, it } from "vitest";
import {
  buildCheckBookHref,
  buildReconcilePayload,
  classifyScannedIsbn,
  computeLiveAuditCounts,
  createShelfAuditSessionState,
  getUnscannedExpectedCopies,
  setMisplacedMoveToShelf,
  shelfAuditCopyKey,
  shouldAcceptContinuousScan,
  type ShelfAuditCatalogResponse,
} from "./shelf-audit.js";

const SAMPLE_CATALOG: ShelfAuditCatalogResponse = {
  shelf_path: "Living Room > Bookcase A > Shelf 1",
  expected_copies: [
    {
      target_type: "read",
      target_id: 10,
      copy_id: 101,
      is_primary: true,
      title: "Dune",
      author: "Frank Herbert",
      isbn13: "9780441172719",
      isbns: ["9780441172719"],
      shelf_location: "Living Room > Bookcase A > Shelf 1",
      inventory_status: null,
      last_verified_at: null,
      book_format: "paperback",
      copy_condition: "good",
    },
    {
      target_type: "candidate",
      target_id: 20,
      copy_id: 201,
      is_primary: true,
      title: "Hyperion",
      author: "Dan Simmons",
      isbn13: "9780553283686",
      isbns: ["9780553283686"],
      shelf_location: "Living Room > Bookcase A > Shelf 1",
      inventory_status: null,
      last_verified_at: null,
      book_format: "hardcover",
      copy_condition: "fine",
    },
  ],
  other_copies: [
    {
      target_type: "read",
      target_id: 30,
      copy_id: 301,
      is_primary: true,
      title: "The Left Hand of Darkness",
      author: "Ursula K. Le Guin",
      isbn13: "9780441478125",
      isbns: ["9780441478125"],
      shelf_location: "Study > Top Shelf",
      inventory_status: null,
      last_verified_at: null,
      book_format: "paperback",
      copy_condition: "good",
    },
  ],
};

describe("shelf-audit continuous scan deduplication and classification", () => {
  it("deduplicates repeated frames within the cooldown window and allows rescans after cooldown", () => {
    const seen = new Map<string, number>();
    expect(shouldAcceptContinuousScan("9780441172719", seen, 1000, 2500)).toBe(true);
    expect(shouldAcceptContinuousScan("9780441172719", seen, 2000, 2500)).toBe(false);
    expect(shouldAcceptContinuousScan("9780553283686", seen, 2100, 2500)).toBe(true);
    expect(shouldAcceptContinuousScan("9780441172719", seen, 3500, 2500)).toBe(true);
  });

  it("classifies matched, misplaced, duplicate, and uncataloged ISBNs and accepts ISBN-10 manual entry", () => {
    let state = createShelfAuditSessionState(SAMPLE_CATALOG);

    // 1. Matched on shelf
    const r1 = classifyScannedIsbn(state, "978-0-441-17271-9");
    expect(r1.ok).toBe(true);
    if (!r1.ok) return;
    expect(r1.outcome).toBe("matched");
    expect(r1.copy?.title).toBe("Dune");
    state = r1.nextState;

    // 2. Duplicate of matched copy
    const rDup = classifyScannedIsbn(state, "9780441172719");
    expect(rDup.ok).toBe(true);
    if (!rDup.ok) return;
    expect(rDup.outcome).toBe("duplicate");
    state = rDup.nextState;

    // 3. Misplaced via ISBN-10 manual input (0441478123 -> 9780441478125)
    const rMisplaced = classifyScannedIsbn(state, "0441478123");
    expect(rMisplaced.ok).toBe(true);
    if (!rMisplaced.ok) return;
    expect(rMisplaced.outcome).toBe("misplaced");
    expect(rMisplaced.copy?.title).toBe("The Left Hand of Darkness");
    expect(rMisplaced.message).toContain("Study > Top Shelf");
    state = rMisplaced.nextState;

    // 4. Uncataloged valid ISBN
    const rUncat = classifyScannedIsbn(state, "9780140449136");
    expect(rUncat.ok).toBe(true);
    if (!rUncat.ok) return;
    expect(rUncat.outcome).toBe("uncataloged");
    state = rUncat.nextState;

    // 5. Duplicate uncataloged ISBN
    const rUncatDup = classifyScannedIsbn(state, "9780140449136");
    expect(rUncatDup.ok).toBe(true);
    if (!rUncatDup.ok) return;
    expect(rUncatDup.outcome).toBe("duplicate");

    // 6. Invalid checksum rejected
    const rBad = classifyScannedIsbn(state, "9780140449130");
    expect(rBad.ok).toBe(false);

    // Live counts and unscanned expected copies
    const counts = computeLiveAuditCounts(state);
    expect(counts.totalExpected).toBe(2);
    expect(counts.verified).toBe(1);
    expect(counts.remainingUnverified).toBe(1);
    expect(counts.misplaced).toBe(1);
    expect(counts.uncataloged).toBe(1);

    const unscanned = getUnscannedExpectedCopies(state);
    expect(unscanned.map((c) => c.title)).toEqual(["Hyperion"]);
  });

  it("builds atomic reconcile payload with approved shelf moves and selected missing copies", () => {
    let state = createShelfAuditSessionState(SAMPLE_CATALOG);
    const r1 = classifyScannedIsbn(state, "9780441172719");
    if (r1.ok) state = r1.nextState;
    const r2 = classifyScannedIsbn(state, "9780441478125");
    if (r2.ok) state = r2.nextState;

    const misplacedKey = state.misplaced[0].key;
    state = setMisplacedMoveToShelf(state, misplacedKey, true);

    const unscannedKey = shelfAuditCopyKey(SAMPLE_CATALOG.expected_copies[1]);
    const missingKeys = new Set([unscannedKey]);

    const counts = computeLiveAuditCounts(state, missingKeys);
    expect(counts.projectedSummary).toEqual({
      total: 3,
      present: 2,
      unverified: 0,
      missing: 1,
    });

    const payload = buildReconcilePayload(state, {
      missingCopyKeys: missingKeys,
      verifiedAt: "2026-12-31",
    });
    expect(payload).toEqual({
      shelf_path: "Living Room > Bookcase A > Shelf 1",
      verified_at: "2026-12-31",
      items: [
        {
          target_type: "read",
          target_id: 10,
          copy_id: 101,
          inventory_status: "present",
          move_to_shelf: false,
        },
        {
          target_type: "read",
          target_id: 30,
          copy_id: 301,
          inventory_status: "present",
          move_to_shelf: true,
        },
        {
          target_type: "candidate",
          target_id: 20,
          copy_id: 201,
          inventory_status: "missing",
          move_to_shelf: false,
        },
      ],
    });
  });

  it("builds Sources Check a book handoff URL with check_isbn", () => {
    expect(buildCheckBookHref("9780140449136")).toBe(
      "/?view=sources&check_isbn=9780140449136",
    );
  });
});
