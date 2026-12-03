import {
  resolveFocusTarget,
  type FocusTarget,
} from "#lib/actions/modal-focus.js";

export const READING_HISTORY_DELETE_TARGETS = ["discover", "shortlist"] as const;

export type ReadingHistoryDeleteTarget = (typeof READING_HISTORY_DELETE_TARGETS)[number];

export type RestoredCandidateSummary = {
  id: number;
  status: string;
};

export const DELETE_TARGET_VALIDATION_MESSAGE =
  'Choose "discover" or "shortlist" for target_status.';

export function parseReadingHistoryDeleteTarget(
  raw: unknown,
): { ok: true; value: ReadingHistoryDeleteTarget } | { ok: false; message: string } {
  if (raw === undefined) {
    return { ok: true, value: "discover" };
  }
  if (typeof raw !== "string") {
    return { ok: false, message: DELETE_TARGET_VALIDATION_MESSAGE };
  }
  const normalized = raw.trim().toLowerCase();
  if (normalized === "discover" || normalized === "shortlist") {
    return { ok: true, value: normalized };
  }
  return { ok: false, message: DELETE_TARGET_VALIDATION_MESSAGE };
}

export function shouldWarnGoodreadsFeedSync(goodreadsUrl: string | null | undefined): boolean {
  return Boolean(goodreadsUrl && goodreadsUrl.trim().length > 0);
}

export function formatReadRemovalConfirmation(params: {
  title: string;
  targetStatus: ReadingHistoryDeleteTarget;
  restoredCandidates?: RestoredCandidateSummary[];
  stillSuppressedByOtherRead?: boolean;
}): string {
  const {
    title,
    targetStatus,
    restoredCandidates = [],
    stillSuppressedByOtherRead = false,
  } = params;
  if (stillSuppressedByOtherRead && restoredCandidates.length === 0) {
    return `Removed "${title}" from read history. Another read edition of this book is still in your history, so catalog recommendations remain suppressed.`;
  }
  if (targetStatus === "shortlist") {
    const movedToShortlist = restoredCandidates.some(
      (candidate) => candidate.status === "saved" || candidate.status === "imported",
    );
    if (movedToShortlist) {
      return `Removed "${title}" from read history and moved it to your Shortlist.`;
    }
    return `Removed "${title}" from read history. No matching catalog book was found for your Shortlist.`;
  }
  const returnedToDiscover = restoredCandidates.some(
    (candidate) => candidate.status === "recommended",
  );
  if (returnedToDiscover) {
    return `Removed "${title}" from read history and returned it to Discover.`;
  }
  return `Removed "${title}" from read history.`;
}

export function buildReadDeletionFocusTargets(params: {
  surface: "history" | "recent";
  nextFocusId: number | null;
  deletedId?: number | null;
}): string[] {
  const { surface, nextFocusId, deletedId = null } = params;
  const targets: string[] = [];
  if (nextFocusId !== null && nextFocusId !== deletedId) {
    targets.push(`[data-remove-read-trigger="${surface}-${nextFocusId}"]`);
  }
  const anyCardSelector =
    deletedId !== null
      ? `[data-remove-read-trigger^="${surface}-"]:not([data-remove-read-trigger="${surface}-${deletedId}"])`
      : `[data-remove-read-trigger^="${surface}-"]`;

  if (surface === "history") {
    targets.push(
      anyCardSelector,
      "#reading-history-rating-filter",
      '[aria-label="Filter and sort read books"] select',
      '[aria-label="Filter history"] button[aria-pressed="true"]',
      "[data-view-heading]",
    );
  } else {
    targets.push(
      anyCardSelector,
      "#recent-reads-view-history",
      '[aria-label="Recent reads"] button',
      "[data-view-heading]",
    );
  }
  return targets;
}

function isMockNodeSkipped(node: HTMLElement): boolean {
  const candidate = node as HTMLElement & {
    inert?: boolean;
    hidden?: boolean;
    disabled?: boolean;
  };
  if (candidate.inert === true || candidate.hidden === true || candidate.disabled === true) {
    return true;
  }
  if (typeof candidate.hasAttribute === "function") {
    if (
      candidate.hasAttribute("inert") ||
      candidate.hasAttribute("hidden") ||
      candidate.hasAttribute("disabled")
    ) {
      return true;
    }
  }
  if (typeof candidate.closest === "function") {
    if (candidate.closest('[inert], [hidden], [aria-hidden="true"], fieldset:disabled')) {
      return true;
    }
  }
  return false;
}

export function preserveFocusAfterReadDeletion(params: {
  surface: "history" | "recent";
  nextFocusId: number | null;
  deletedId?: number | null;
  root?: ParentNode;
}): boolean {
  const doc =
    params.root ??
    (typeof document !== "undefined" ? document : undefined);
  if (!doc) {
    return false;
  }
  const selectors: FocusTarget[] = buildReadDeletionFocusTargets(params);
  if (typeof doc.querySelectorAll === "function") {
    const resolved = resolveFocusTarget(selectors, doc);
    if (resolved) {
      resolved.focus({ preventScroll: true });
      return true;
    }
    return false;
  }
  if (typeof doc.querySelector !== "function") {
    return false;
  }
  for (const selector of buildReadDeletionFocusTargets(params)) {
    const candidate = doc.querySelector<HTMLElement>(selector);
    if (
      candidate &&
      typeof candidate.focus === "function" &&
      !isMockNodeSkipped(candidate)
    ) {
      candidate.focus({ preventScroll: true });
      return true;
    }
  }
  return false;
}
