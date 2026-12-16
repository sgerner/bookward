export const RATING_VALIDATION_MESSAGE =
  "Rating must be in 0.25-star increments from 0.25 to 5, or null for unrated.";
export const HISTORY_ID_VALIDATION_MESSAGE = "Choose a valid reading history entry.";

export const QUARTER_STAR_RATINGS: readonly number[] = Array.from(
  { length: 20 },
  (_, index) => (index + 1) / 4,
);

export type ParsedValue<T> =
  | { ok: true; value: T }
  | { ok: false; message: string };

const hasOwn = (record: object, key: PropertyKey): boolean =>
  Object.prototype.hasOwnProperty.call(record, key);

function hasAnyOwnKeys(record: object): boolean {
  for (const key in record) {
    if (hasOwn(record, key)) return true;
  }
  return false;
}

export function isQuarterStarRating(value: unknown, max = 5): value is number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return false;
  }
  const maxSteps = Math.round(max * 4);
  const steps = Math.round(value * 4);
  return steps >= 1 && steps <= maxSteps && Math.abs(value * 4 - steps) <= 1e-9;
}

export function parseStarRating(raw: unknown): ParsedValue<number | null> {
  if (raw === null) {
    return { ok: true, value: null };
  }
  if (raw === undefined || typeof raw === "boolean") {
    return { ok: false, message: RATING_VALIDATION_MESSAGE };
  }
  if (typeof raw === "number") {
    if (isQuarterStarRating(raw)) {
      return { ok: true, value: Math.round(raw * 4) / 4 };
    }
    return { ok: false, message: RATING_VALIDATION_MESSAGE };
  }
  if (typeof raw === "string") {
    const trimmed = raw.trim();
    if (/^\d+(?:\.\d+)?$/.test(trimmed)) {
      const parsed = Number(trimmed);
      if (isQuarterStarRating(parsed)) {
        return { ok: true, value: Math.round(parsed * 4) / 4 };
      }
    }
    return { ok: false, message: RATING_VALIDATION_MESSAGE };
  }
  return { ok: false, message: RATING_VALIDATION_MESSAGE };
}

export const parseWholeStarRating = parseStarRating;
export const parseQuarterStarRating = parseStarRating;

export function parseReadingHistoryId(raw: unknown): ParsedValue<number> {
  if (typeof raw === "boolean") {
    return { ok: false, message: HISTORY_ID_VALIDATION_MESSAGE };
  }
  if (typeof raw === "number") {
    if (Number.isSafeInteger(raw) && raw > 0) {
      return { ok: true, value: raw };
    }
    return { ok: false, message: HISTORY_ID_VALIDATION_MESSAGE };
  }
  if (typeof raw === "string") {
    const trimmed = raw.trim();
    if (/^[1-9]\d*$/.test(trimmed)) {
      const parsed = Number(trimmed);
      if (Number.isSafeInteger(parsed) && parsed > 0) {
        return { ok: true, value: parsed };
      }
    }
  }
  return { ok: false, message: HISTORY_ID_VALIDATION_MESSAGE };
}

export function effectiveBookRating(
  id: number,
  serverRating: number | null | undefined,
  overrides: Record<number, number | null>,
): number | null {
  if (hasOwn(overrides, id)) {
    return overrides[id];
  }
  return serverRating ?? null;
}

export function applyRatingOverrides<T extends { id: number; rating: number | null }>(
  items: readonly T[],
  overrides: Record<number, number | null>,
): T[] {
  return items.map((item) => {
    const rating = effectiveBookRating(item.id, item.rating, overrides);
    return rating === item.rating ? item : { ...item, rating };
  });
}

export function starButtonLabel(rating: number): string {
  return `${rating} ${rating === 1 ? "star" : "stars"}`;
}

export function formatRatingConfirmation(title: string, rating: number | null): string {
  if (rating === null) {
    return `Cleared rating for "${title}". Marked as unrated.`;
  }
  return `Rated "${title}" ${starButtonLabel(rating)}.`;
}

export type RatingSurface = "history" | "recent";

export type FocusableElementLike = {
  focus: () => void;
  isConnected?: boolean;
};

export type FocusGroupElementLike = {
  getAttribute?: (name: string) => string | null;
  contains?: (node: unknown) => boolean;
  querySelector?: (selector: string) => FocusableElementLike | null;
};

export type FocusDocumentLike = {
  activeElement: unknown;
  body?: unknown;
  querySelector: (selector: string) => FocusableElementLike | null;
  querySelectorAll?: (selector: string) => ArrayLike<FocusGroupElementLike>;
};

function resolveEmptySurfaceTarget(
  doc: FocusDocumentLike,
  surface: RatingSurface,
): FocusableElementLike | null {
  if (surface === "recent") {
    return (
      doc.querySelector("#recent-reads-view-history") ??
      doc.querySelector("#reading-history-rating-filter") ??
      doc.querySelector('[aria-label="Filter read books by rating"]')
    );
  }
  return (
    doc.querySelector("#reading-history-rating-filter") ??
    doc.querySelector("#recent-reads-view-history") ??
    doc.querySelector('[aria-label="Filter read books by rating"]')
  );
}

export function preserveRatingFocusAfterUpdate(params: {
  doc: FocusDocumentLike | null | undefined;
  surface: RatingSurface;
  itemId: number;
  hadFocus: boolean;
  clearedViaButton: boolean;
  previousIndex?: number;
}): void {
  const { doc, surface, itemId, hadFocus, clearedViaButton, previousIndex } = params;
  if (!hadFocus || !doc) return;

  const targetGroupKey = `${surface}-${itemId}`;
  const remainingGroups = doc.querySelectorAll
    ? Array.from(doc.querySelectorAll(`[data-rating-group^="${surface}-"]`))
    : null;
  const currentIndex = remainingGroups
    ? remainingGroups.findIndex(
        (group) => group.getAttribute?.("data-rating-group") === targetGroupKey,
      )
    : -1;
  const stayedAtSlot =
    remainingGroups === null ||
    previousIndex === undefined ||
    previousIndex < 0 ||
    currentIndex === previousIndex;

  if (clearedViaButton && stayedAtSlot) {
    const firstStar = doc.querySelector(`[data-rating-star="${surface}-${itemId}-1"]`);
    if (firstStar) {
      firstStar.focus();
      return;
    }
  }

  const active = doc.activeElement as FocusableElementLike | null | undefined;
  const lostFocus =
    !active ||
    (doc.body !== undefined && active === doc.body) ||
    active.isConnected === false;

  if (!lostFocus) return;

  if (stayedAtSlot) {
    const sameItemFirstStar = doc.querySelector(`[data-rating-star="${surface}-${itemId}-1"]`);
    if (sameItemFirstStar) {
      sameItemFirstStar.focus();
      return;
    }
  }

  if (remainingGroups !== null) {
    if (remainingGroups.length > 0) {
      const normalizedSlot =
        typeof previousIndex === "number" && previousIndex >= 0 ? previousIndex : 0;
      const targetGroup =
        remainingGroups[Math.min(normalizedSlot, remainingGroups.length - 1)];
      const groupTarget =
        targetGroup?.querySelector?.('[role="radio"][tabindex="0"]') ??
        targetGroup?.querySelector?.('[data-rating-star$="-1"]');
      if (groupTarget) {
        groupTarget.focus();
        return;
      }
    } else {
      resolveEmptySurfaceTarget(doc, surface)?.focus();
      return;
    }
  }

  const fallback =
    doc.querySelector(`[data-rating-group^="${surface}-"] [role="radio"][tabindex="0"]`) ??
    doc.querySelector(`[data-rating-star^="${surface}-"][data-rating-star$="-1"]`) ??
    resolveEmptySurfaceTarget(doc, surface);
  fallback?.focus();
}

export type ReadingHistoryCommittedPatch = {
  rating?: number | null;
  read_at?: string | null;
  review?: string;
  source?: string;
  completions?: Array<{
    id: number;
    read_id?: number;
    read_at: string | null;
    rating: number | null;
    review?: string;
    source?: string;
    created_at?: string;
  }>;
};

export type RatingSaveOutput =
  | number
  | null
  | {
      rating: number | null;
      source?: string;
      job_id?: string | null;
      committedPatch?: ReadingHistoryCommittedPatch;
    };

export type RatingSaveFn = (id: number, rating: number | null) => Promise<RatingSaveOutput>;

function normalizeSaveOutput(output: RatingSaveOutput): {
  rating: number | null;
  source?: string;
  jobId: string | null;
  committedPatch?: ReadingHistoryCommittedPatch;
} {
  if (output === null || typeof output === "number") {
    return { rating: output, jobId: null };
  }
  return {
    rating: output.rating ?? null,
    ...(output.source ? { source: output.source } : {}),
    jobId: output.job_id ?? null,
    ...(output.committedPatch !== undefined ? { committedPatch: output.committedPatch } : {}),
  };
}

export type RatingControllerState = {
  overrides: Record<number, number | null>;
  committed: Record<number, number | null>;
  pendingIds: Set<number>;
};

export type ReadingHistoryRatingControllerOptions = {
  saveRating: RatingSaveFn;
  onStateChange?: (state: RatingControllerState) => void;
  onItemRatingChange?: (id: number, rating: number | null) => void;
  onCommittedSuccess?: (result: {
    id: number;
    title: string;
    rating: number | null;
    source?: string;
    jobId?: string | null;
    committedPatch?: ReadingHistoryCommittedPatch;
  }) => void;
  onRollbackError?: (result: {
    id: number;
    title: string;
    revertedRating: number | null;
    serverMutatedBeforeFailure: boolean;
    committedSource?: string;
    committedPatch?: ReadingHistoryCommittedPatch;
    jobId?: string | null;
    error: unknown;
  }) => void;
  afterDomUpdate?: () => Promise<void>;
  doc?: FocusDocumentLike | null;
};

export function createReadingHistoryRatingController(
  options: ReadingHistoryRatingControllerOptions,
) {
  let overrides: Record<number, number | null> = {};
  let committed: Record<number, number | null> = {};
  let pendingIds = new Set<number>();
  const inFlightIds = new Set<number>();
  const inFlightPromises = new Map<number, Promise<void>>();
  const queuedById = new Map<
    number,
    {
      title: string;
      rating: number | null;
      surface: RatingSurface;
      triggerElement: unknown;
    }
  >();

  function captureSurfaceGroupFocus(params: {
    doc: FocusDocumentLike | null;
    surface: RatingSurface;
    itemId: number;
    triggerElement?: unknown;
  }): { hadFocus: boolean; previousIndex: number } {
    const { doc, surface, itemId, triggerElement = null } = params;
    const active = doc?.activeElement as FocusableElementLike | null | undefined;
    if (
      !doc ||
      !active ||
      (doc.body !== undefined && active === doc.body) ||
      active.isConnected === false
    ) {
      return { hadFocus: false, previousIndex: -1 };
    }

    const targetGroupKey = `${surface}-${itemId}`;
    const groups = doc.querySelectorAll
      ? Array.from(doc.querySelectorAll(`[data-rating-group^="${surface}-"]`))
      : null;
    const groupIndex = groups
      ? groups.findIndex(
          (group) =>
            group.getAttribute?.("data-rating-group") === targetGroupKey ||
            (triggerElement != null && group.contains?.(triggerElement) === true),
        )
      : -1;
    const targetGroup =
      (groupIndex >= 0 && groups ? groups[groupIndex] : null) ??
      (doc.querySelector(`[data-rating-group="${targetGroupKey}"]`) as
        | FocusGroupElementLike
        | null) ??
      (triggerElement != null &&
      typeof (triggerElement as { closest?: unknown }).closest === "function"
        ? ((
            triggerElement as {
              closest: (selector: string) => FocusGroupElementLike | null;
            }
          ).closest("[data-rating-group]") ?? null)
        : null);

    const triggerConnected =
      triggerElement != null &&
      (triggerElement as FocusableElementLike).isConnected !== false;
    const hadFocus = Boolean(
      (triggerConnected && active === triggerElement) ||
        (targetGroup &&
          (active === targetGroup || targetGroup.contains?.(active) === true)),
    );

    return {
      hadFocus,
      previousIndex: hadFocus ? groupIndex : -1,
    };
  }

  const emitState = () => {
    options.onStateChange?.({
      overrides,
      committed,
      pendingIds,
    });
  };

  function getState(): RatingControllerState {
    return { overrides, committed, pendingIds };
  }

  function reconcileServerHistory(): void {
    if (pendingIds.size === 0) {
      const hasCommitted = hasAnyOwnKeys(committed);
      const hasOverrides = hasAnyOwnKeys(overrides);
      if (!hasCommitted && !hasOverrides) {
        return;
      }
      if (hasCommitted) committed = {};
      if (hasOverrides) overrides = {};
      emitState();
      return;
    }
    let removedCommitted = false;
    for (const key in committed) {
      if (hasOwn(committed, key) && !pendingIds.has(Number(key))) {
        removedCommitted = true;
        break;
      }
    }
    let removedOverrides = false;
    for (const key in overrides) {
      if (hasOwn(overrides, key) && !pendingIds.has(Number(key))) {
        removedOverrides = true;
        break;
      }
    }
    if (!removedCommitted && !removedOverrides) {
      return;
    }
    if (removedCommitted) {
      const nextCommitted: Record<number, number | null> = {};
      for (const id of pendingIds) {
        if (hasOwn(committed, id)) {
          nextCommitted[id] = committed[id];
        }
      }
      committed = nextCommitted;
    }
    if (removedOverrides) {
      const nextOverrides: Record<number, number | null> = {};
      for (const id of pendingIds) {
        if (hasOwn(overrides, id)) {
          nextOverrides[id] = overrides[id];
        }
      }
      overrides = nextOverrides;
    }
    emitState();
  }

  function update(
    item: { id: number; title: string; rating: number | null },
    nextRating: number | null,
    surface: RatingSurface = "history",
    triggerElement: unknown = null,
    clearedViaButton = false,
  ): Promise<void> {
    const currentRating = effectiveBookRating(item.id, item.rating, overrides);
    if (!inFlightIds.has(item.id) && currentRating === nextRating) {
      return Promise.resolve();
    }
    if (
      inFlightIds.has(item.id) &&
      currentRating === nextRating &&
      (!queuedById.has(item.id) || queuedById.get(item.id)?.rating === nextRating)
    ) {
      return inFlightPromises.get(item.id) ?? Promise.resolve();
    }

    const resolvedDoc =
      options.doc !== undefined
        ? options.doc
        : typeof document !== "undefined"
          ? (document as unknown as FocusDocumentLike)
          : null;
    const { hadFocus, previousIndex } = captureSurfaceGroupFocus({
      doc: resolvedDoc,
      surface,
      itemId: item.id,
      triggerElement,
    });

    if (!hasOwn(committed, item.id)) {
      committed = { ...committed, [item.id]: currentRating };
    }

    overrides = { ...overrides, [item.id]: nextRating };
    if (!pendingIds.has(item.id)) {
      pendingIds = new Set([...pendingIds, item.id]);
    }
    emitState();
    options.onItemRatingChange?.(item.id, nextRating);

    if (hadFocus && resolvedDoc) {
      const flush = options.afterDomUpdate ?? (() => Promise.resolve());
      void flush().then(() => {
        preserveRatingFocusAfterUpdate({
          doc: resolvedDoc,
          surface,
          itemId: item.id,
          hadFocus: true,
          clearedViaButton,
          previousIndex,
        });
      });
    }

    if (inFlightIds.has(item.id)) {
      queuedById.set(item.id, {
        title: item.title,
        rating: nextRating,
        surface,
        triggerElement,
      });
      return inFlightPromises.get(item.id) ?? Promise.resolve();
    }

    inFlightIds.add(item.id);
    const runPromise = (async () => {
      let targetTitle = item.title;
      let targetRating: number | null = nextRating;
      let targetSurface: RatingSurface = surface;
      let targetTriggerElement: unknown = triggerElement;
      let mutatedOnServerInRun = false;
      let lastCommittedSource: string | undefined = undefined;
      let lastCommittedPatch: ReadingHistoryCommittedPatch | undefined = undefined;
      let lastCommittedJobId: string | null = null;
      let postSettleFocus: {
        hadFocus: boolean;
        previousIndex: number;
        surface: RatingSurface;
      } | null = null;

      try {
        while (true) {
          try {
            const rawSaved = await options.saveRating(item.id, targetRating);
            const saved = normalizeSaveOutput(rawSaved);
            const savedRating = saved.rating;
            if (saved.source !== undefined) {
              lastCommittedSource = saved.source;
            }
            if (saved.committedPatch !== undefined) {
              lastCommittedPatch = saved.committedPatch;
            }
            if (saved.jobId !== null) {
              lastCommittedJobId = saved.jobId;
            }
            committed = { ...committed, [item.id]: savedRating };
            mutatedOnServerInRun = true;

            const queued = queuedById.get(item.id);
            if (queued !== undefined) {
              queuedById.delete(item.id);
              if (queued.rating === savedRating) {
                const commitFocus = captureSurfaceGroupFocus({
                  doc: resolvedDoc,
                  surface: queued.surface,
                  itemId: item.id,
                  triggerElement: queued.triggerElement,
                });
                postSettleFocus = {
                  ...commitFocus,
                  surface: queued.surface,
                };
                overrides = { ...overrides, [item.id]: savedRating };
                emitState();
                options.onItemRatingChange?.(item.id, savedRating);
                options.onCommittedSuccess?.({
                  id: item.id,
                  title: queued.title,
                  rating: savedRating,
                  ...(lastCommittedSource !== undefined ? { source: lastCommittedSource } : {}),
                  ...(lastCommittedPatch !== undefined ? { committedPatch: lastCommittedPatch } : {}),
                  ...(lastCommittedJobId !== null ? { jobId: lastCommittedJobId } : {}),
                });
                break;
              }
              targetTitle = queued.title;
              targetRating = queued.rating;
              targetSurface = queued.surface;
              targetTriggerElement = queued.triggerElement;
              continue;
            }

            const commitFocus = captureSurfaceGroupFocus({
              doc: resolvedDoc,
              surface: targetSurface,
              itemId: item.id,
              triggerElement: targetTriggerElement,
            });
            postSettleFocus = {
              ...commitFocus,
              surface: targetSurface,
            };
            overrides = { ...overrides, [item.id]: savedRating };
            emitState();
            options.onItemRatingChange?.(item.id, savedRating);
            options.onCommittedSuccess?.({
              id: item.id,
              title: targetTitle,
              rating: savedRating,
              ...(lastCommittedSource !== undefined ? { source: lastCommittedSource } : {}),
              ...(lastCommittedPatch !== undefined ? { committedPatch: lastCommittedPatch } : {}),
              ...(lastCommittedJobId !== null ? { jobId: lastCommittedJobId } : {}),
            });
            break;
          } catch (error) {
            const queued = queuedById.get(item.id);
            if (queued !== undefined) {
              queuedById.delete(item.id);
              targetTitle = queued.title;
              targetRating = queued.rating;
              targetSurface = queued.surface;
              targetTriggerElement = queued.triggerElement;
              continue;
            }

            const rollbackFocus = captureSurfaceGroupFocus({
              doc: resolvedDoc,
              surface: targetSurface,
              itemId: item.id,
              triggerElement: targetTriggerElement,
            });
            postSettleFocus = {
              ...rollbackFocus,
              surface: targetSurface,
            };
            const revertedRating = hasOwn(committed, item.id) ? committed[item.id] : null;
            overrides = { ...overrides, [item.id]: revertedRating };
            emitState();
            options.onItemRatingChange?.(item.id, revertedRating);
            options.onRollbackError?.({
              id: item.id,
              title: targetTitle,
              revertedRating,
              serverMutatedBeforeFailure: mutatedOnServerInRun,
              ...(lastCommittedSource !== undefined ? { committedSource: lastCommittedSource } : {}),
              ...(lastCommittedPatch !== undefined ? { committedPatch: lastCommittedPatch } : {}),
              ...(lastCommittedJobId !== null ? { jobId: lastCommittedJobId } : {}),
              error,
            });
            break;
          }
        }
      } finally {
        inFlightIds.delete(item.id);
        inFlightPromises.delete(item.id);
        if (pendingIds.has(item.id)) {
          const nextPending = new Set(pendingIds);
          nextPending.delete(item.id);
          pendingIds = nextPending;
        }
        emitState();
      }

      if (postSettleFocus?.hadFocus && resolvedDoc) {
        const flush = options.afterDomUpdate ?? (() => Promise.resolve());
        await flush();
        preserveRatingFocusAfterUpdate({
          doc: resolvedDoc,
          surface: postSettleFocus.surface,
          itemId: item.id,
          hadFocus: true,
          clearedViaButton: false,
          previousIndex: postSettleFocus.previousIndex,
        });
      }
    })();

    inFlightPromises.set(item.id, runPromise);
    return runPromise;
  }

  function clearSettledOverride(id: number): void {
    if (pendingIds.has(id)) return;
    let changed = false;
    if (hasOwn(overrides, id)) {
      const nextOverrides = { ...overrides };
      delete nextOverrides[id];
      overrides = nextOverrides;
      changed = true;
    }
    if (hasOwn(committed, id)) {
      const nextCommitted = { ...committed };
      delete nextCommitted[id];
      committed = nextCommitted;
      changed = true;
    }
    if (changed) {
      emitState();
    }
  }

  return {
    getState,
    reconcileServerHistory,
    clearSettledOverride,
    update,
  };
}
