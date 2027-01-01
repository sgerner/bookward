import type { BookCopy } from "#lib/book-copies.js";
import { canonicalIsbn } from "#lib/reading-history-metadata.js";
import {
  computeShelfAuditSummary,
  type InventoryStatus,
  type ShelfAuditSummary,
} from "#lib/shelf-acquisition.js";

export const MAX_SHELF_AUDIT_ITEMS = 2000;
export const DEFAULT_CONTINUOUS_SCAN_COOLDOWN_MS = 2500;

export type ShelfAuditTargetType = "read" | "candidate";

export type ShelfAuditCopy = {
  target_type: ShelfAuditTargetType;
  target_id: number;
  copy_id: number | null;
  is_primary: boolean;
  title: string;
  author: string;
  isbn13: string | null;
  isbns: string[];
  shelf_location: string | null;
  inventory_status: InventoryStatus | null;
  last_verified_at: string | null;
  book_format: string | null;
  copy_condition: string | null;
};

export type ShelfAuditCatalogResponse = {
  shelf_path: string;
  expected_copies: ShelfAuditCopy[];
  other_copies: ShelfAuditCopy[];
};

export type ShelfAuditReconcileItem = {
  target_type: ShelfAuditTargetType;
  target_id: number;
  copy_id: number | null;
  inventory_status: InventoryStatus;
  move_to_shelf: boolean;
};

export type ShelfAuditUpdatedParent = {
  id: number;
  shelf_location: string | null;
  inventory_status: InventoryStatus | null;
  last_verified_at: string | null;
  copies: BookCopy[];
  copy_count: number;
};

export type ShelfAuditReconcileResult = {
  shelf_path: string;
  verified_at: string;
  verified_count: number;
  moved_count: number;
  missing_count: number;
  total_updated: number;
  updated_reads: ShelfAuditUpdatedParent[];
  updated_candidates: ShelfAuditUpdatedParent[];
};

export type ShelfAuditMisplacedEntry = {
  key: string;
  isbn: string;
  copy: ShelfAuditCopy;
  moveToShelf: boolean;
};

export type ShelfAuditMatchedEntry = {
  key: string;
  isbn: string;
  copy: ShelfAuditCopy;
};

export type ShelfAuditScanOutcome =
  | "matched"
  | "misplaced"
  | "duplicate"
  | "uncataloged";

export type ShelfAuditSessionState = {
  shelfPath: string;
  expectedCopies: ShelfAuditCopy[];
  otherCopies: ShelfAuditCopy[];
  matched: ShelfAuditMatchedEntry[];
  misplaced: ShelfAuditMisplacedEntry[];
  uncataloged: string[];
};

export type ShelfAuditClassificationResult =
  | {
      ok: false;
      error: string;
    }
  | {
      ok: true;
      outcome: ShelfAuditScanOutcome;
      isbn: string;
      message: string;
      copy?: ShelfAuditCopy;
      nextState: ShelfAuditSessionState;
    };

export type ShelfAuditLiveCounts = {
  totalExpected: number;
  verified: number;
  remainingUnverified: number;
  misplaced: number;
  uncataloged: number;
  projectedSummary: ShelfAuditSummary;
};

export function shelfAuditCopyKey(copy: {
  target_type: ShelfAuditTargetType;
  target_id: number;
  copy_id: number | null;
}): string {
  return `${copy.target_type}:${copy.target_id}:${copy.copy_id ?? "primary"}`;
}

export function createShelfAuditSessionState(
  catalog: ShelfAuditCatalogResponse,
): ShelfAuditSessionState {
  return {
    shelfPath: catalog.shelf_path,
    expectedCopies: catalog.expected_copies.slice(),
    otherCopies: catalog.other_copies.slice(),
    matched: [],
    misplaced: [],
    uncataloged: [],
  };
}

export function shouldAcceptContinuousScan(
  isbn: string,
  lastDetectedAtByIsbn: Map<string, number>,
  nowMs: number,
  cooldownMs = DEFAULT_CONTINUOUS_SCAN_COOLDOWN_MS,
): boolean {
  const prev = lastDetectedAtByIsbn.get(isbn);
  if (prev !== undefined && nowMs - prev < cooldownMs) {
    return false;
  }
  lastDetectedAtByIsbn.set(isbn, nowMs);
  return true;
}

function copyMatchesIsbn(copy: ShelfAuditCopy, isbn13: string): boolean {
  if (copy.isbn13 === isbn13) return true;
  return Array.isArray(copy.isbns) && copy.isbns.includes(isbn13);
}

export function classifyScannedIsbn(
  state: ShelfAuditSessionState,
  rawIsbn: string,
): ShelfAuditClassificationResult {
  const normalized = canonicalIsbn(rawIsbn);
  if (!normalized || !/^97[89][0-9]{10}$/.test(normalized)) {
    return {
      ok: false,
      error: "Enter a valid 10-digit or 13-digit ISBN with a valid checksum.",
    };
  }

  const matchedKeys = new Set(state.matched.map((entry) => entry.key));
  const misplacedKeys = new Set(state.misplaced.map((entry) => entry.key));

  // 1. Check expected copies on the target shelf first.
  const matchingExpected = state.expectedCopies.filter((copy) =>
    copyMatchesIsbn(copy, normalized),
  );
  const unscannedExpected = matchingExpected.find(
    (copy) => !matchedKeys.has(shelfAuditCopyKey(copy)),
  );
  if (unscannedExpected) {
    const key = shelfAuditCopyKey(unscannedExpected);
    const nextState: ShelfAuditSessionState = {
      ...state,
      matched: [
        { key, isbn: normalized, copy: unscannedExpected },
        ...state.matched,
      ],
    };
    return {
      ok: true,
      outcome: "matched",
      isbn: normalized,
      copy: unscannedExpected,
      message: `Verified on shelf: ${unscannedExpected.title}`,
      nextState,
    };
  }

  // 2. Check active copies elsewhere in the library (misplaced from another shelf).
  const matchingOther = state.otherCopies.filter((copy) =>
    copyMatchesIsbn(copy, normalized),
  );
  const unscannedOther = matchingOther.find(
    (copy) => !misplacedKeys.has(shelfAuditCopyKey(copy)),
  );
  if (unscannedOther) {
    const key = shelfAuditCopyKey(unscannedOther);
    const recordedShelf = unscannedOther.shelf_location ?? "Unassigned";
    const nextState: ShelfAuditSessionState = {
      ...state,
      misplaced: [
        {
          key,
          isbn: normalized,
          copy: unscannedOther,
          moveToShelf: false,
        },
        ...state.misplaced,
      ],
    };
    return {
      ok: true,
      outcome: "misplaced",
      isbn: normalized,
      copy: unscannedOther,
      message: `Misplaced: ${unscannedOther.title} (recorded on ${recordedShelf})`,
      nextState,
    };
  }

  // 3. If it already matched a catalog copy (expected or misplaced) or uncataloged ISBN, it's a duplicate.
  if (
    matchingExpected.length > 0 ||
    matchingOther.length > 0 ||
    state.uncataloged.includes(normalized)
  ) {
    const existingCopy = matchingExpected[0] ?? matchingOther[0];
    return {
      ok: true,
      outcome: "duplicate",
      isbn: normalized,
      copy: existingCopy,
      message: existingCopy
        ? `Already scanned: ${existingCopy.title}`
        : `Already scanned uncataloged ISBN ${normalized}`,
      nextState: state,
    };
  }

  // 4. Uncataloged ISBN not found in the library.
  const nextState: ShelfAuditSessionState = {
    ...state,
    uncataloged: [normalized, ...state.uncataloged],
  };
  return {
    ok: true,
    outcome: "uncataloged",
    isbn: normalized,
    message: `Uncataloged ISBN ${normalized} — not found in your library.`,
    nextState,
  };
}

export function setMisplacedMoveToShelf(
  state: ShelfAuditSessionState,
  key: string,
  moveToShelf: boolean,
): ShelfAuditSessionState {
  return {
    ...state,
    misplaced: state.misplaced.map((entry) =>
      entry.key === key ? { ...entry, moveToShelf } : entry,
    ),
  };
}

export function getUnscannedExpectedCopies(
  state: ShelfAuditSessionState,
): ShelfAuditCopy[] {
  const matchedKeys = new Set(state.matched.map((entry) => entry.key));
  return state.expectedCopies.filter(
    (copy) => !matchedKeys.has(shelfAuditCopyKey(copy)),
  );
}

export function computeLiveAuditCounts(
  state: ShelfAuditSessionState,
  missingCopyKeys: ReadonlySet<string> = new Set(),
): ShelfAuditLiveCounts {
  const matchedKeys = new Set(state.matched.map((entry) => entry.key));
  const totalExpected = state.expectedCopies.length;
  const verified = state.matched.length;
  const remainingUnverified = Math.max(0, totalExpected - verified);

  const projectedItems: Array<{
    inventory_status: InventoryStatus | null;
    disposition_status: null;
  }> = state.expectedCopies.map((copy) => {
    const key = shelfAuditCopyKey(copy);
    if (matchedKeys.has(key)) {
      return { inventory_status: "present", disposition_status: null };
    }
    if (missingCopyKeys.has(key)) {
      return { inventory_status: "missing", disposition_status: null };
    }
    return {
      inventory_status: copy.inventory_status,
      disposition_status: null,
    };
  });
  for (const entry of state.misplaced) {
    if (entry.moveToShelf) {
      projectedItems.push({
        inventory_status: "present",
        disposition_status: null,
      });
    }
  }

  return {
    totalExpected,
    verified,
    remainingUnverified,
    misplaced: state.misplaced.length,
    uncataloged: state.uncataloged.length,
    projectedSummary: computeShelfAuditSummary(projectedItems),
  };
}

export function buildReconcilePayload(
  state: ShelfAuditSessionState,
  options: {
    missingCopyKeys: ReadonlySet<string>;
    verifiedAt: string;
  },
): {
  shelf_path: string;
  verified_at: string;
  items: ShelfAuditReconcileItem[];
} {
  const items: ShelfAuditReconcileItem[] = [];
  const matchedKeys = new Set<string>();

  for (const entry of state.matched) {
    matchedKeys.add(entry.key);
    items.push({
      target_type: entry.copy.target_type,
      target_id: entry.copy.target_id,
      copy_id: entry.copy.copy_id,
      inventory_status: "present",
      move_to_shelf: false,
    });
  }

  for (const entry of state.misplaced) {
    items.push({
      target_type: entry.copy.target_type,
      target_id: entry.copy.target_id,
      copy_id: entry.copy.copy_id,
      inventory_status: "present",
      move_to_shelf: entry.moveToShelf,
    });
  }

  for (const copy of state.expectedCopies) {
    const key = shelfAuditCopyKey(copy);
    if (matchedKeys.has(key)) continue;
    if (!options.missingCopyKeys.has(key)) continue;
    items.push({
      target_type: copy.target_type,
      target_id: copy.target_id,
      copy_id: copy.copy_id,
      inventory_status: "missing",
      move_to_shelf: false,
    });
  }

  return {
    shelf_path: state.shelfPath,
    verified_at: options.verifiedAt,
    items,
  };
}

export function buildCheckBookHref(isbn: string): string {
  return `/?view=sources&check_isbn=${encodeURIComponent(isbn)}`;
}
