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
  const normalized = raw.trim();
  if (normalized === "discover" || normalized === "shortlist") {
    return { ok: true, value: normalized };
  }
  return { ok: false, message: DELETE_TARGET_VALIDATION_MESSAGE };
}

export function shouldWarnGoodreadsFeedSync(
  goodreadsUrl: string | null | undefined,
): boolean {
  return Boolean((goodreadsUrl ?? "").trim());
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
    (candidate) => candidate.status === "recommended" || candidate.status === "new",
  );
  if (returnedToDiscover) {
    return `Removed "${title}" from read history and returned it to Discover.`;
  }
  return `Removed "${title}" from read history.`;
}

export function preserveFocusAfterReadDeletion(params: {
  surface: "history" | "recent";
  nextFocusId: number | null;
  root?: ParentNode;
}): boolean {
  const doc =
    params.root ??
    (typeof document !== "undefined" ? document : undefined);
  if (!doc || typeof doc.querySelector !== "function") {
    return false;
  }
  if (params.nextFocusId !== null) {
    const trigger = doc.querySelector<HTMLElement>(
      `[data-remove-read-trigger="${params.surface}-${params.nextFocusId}"]`,
    );
    if (trigger && typeof trigger.focus === "function") {
      trigger.focus({ preventScroll: true });
      return true;
    }
  }
  const fallbackSelectors =
    params.surface === "history"
      ? [
          '[data-remove-read-trigger^="history-"]',
          "#reading-history-rating-filter",
          '[aria-label="Filter and sort read books"] select',
          '[aria-label="Filter history"] button[aria-pressed="true"]',
        ]
      : [
          '[data-remove-read-trigger^="recent-"]',
          "#recent-reads-view-history",
          '[aria-label="Recent reads"] button',
        ];
  for (const selector of fallbackSelectors) {
    const candidate = doc.querySelector<HTMLElement>(selector);
    if (candidate && typeof candidate.focus === "function") {
      candidate.focus({ preventScroll: true });
      return true;
    }
  }
  return false;
}
