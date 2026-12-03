import { tick } from "svelte";
import { payloadErrorMessage } from "#lib/client-errors.js";
import {
  createReadingHistoryRatingController,
  formatRatingConfirmation,
} from "#lib/reading-history-ratings.js";
import type { ReadingHistoryItem } from "./types.js";

export type CachedReadingHistoryEntry = {
  items: ReadingHistoryItem[];
  state: "idle" | "loading" | "ready" | "error";
  error: string;
  needsScoreRefresh: boolean;
  appliedScoreRefreshVersion: number;
  isPanelMounted: boolean;
};

const readingHistoryCache = new WeakMap<object, CachedReadingHistoryEntry>();

export function getOrCreateReadingHistoryCacheEntry(
  cacheKey: object,
): CachedReadingHistoryEntry {
  let entry = readingHistoryCache.get(cacheKey);
  if (!entry) {
    entry = {
      items: [],
      state: "idle",
      error: "",
      needsScoreRefresh: false,
      appliedScoreRefreshVersion: 0,
      isPanelMounted: false,
    };
    readingHistoryCache.set(cacheKey, entry);
  }
  return entry;
}

export function markCachedReadingHistoryRating(
  cacheKey: object,
  id: number,
  rating: number | null,
) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry) return;
  entry.items = entry.items.map((item) =>
    item.id === id ? { ...item, rating } : item,
  );
}

export function markCachedReadingHistorySource(
  cacheKey: object,
  id: number,
  source: string,
) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || !source) return;
  entry.items = entry.items.map((item) =>
    item.id === id ? { ...item, source } : item,
  );
}

export function markCachedReadingHistoryDate(
  cacheKey: object,
  id: number,
  readAt: string | null,
  source?: string,
) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry) return;
  entry.items = entry.items.map((item) =>
    item.id === id
      ? {
          ...item,
          read_at: readAt,
          ...(source ? { source } : {}),
        }
      : item,
  );
}

export function markCachedReadingHistoryScoreRefreshNeeded(cacheKey: object) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || entry.state !== "ready" || entry.isPanelMounted) return;
  entry.needsScoreRefresh = true;
}

type RatingListener = (state: {
  overrides: Record<number, number | null>;
  pendingIds: Set<number>;
}) => void;

type ItemRatingListener = (id: number, rating: number | null) => void;
type ItemSourceListener = (id: number, source: string) => void;
type ScoreRefreshListener = () => void;

type SharedRatingSessionHandlers = {
  getProfileHeaders: () => Record<string, string>;
  announceSuccess: (message: string) => void;
  announceError: (message: string) => void;
  onItemRated?: (id: number, rating: number | null) => void;
  beginScoreMutation?: (actionKey: string) => {
    seq: number;
    finish: () => void;
  };
  onScoreJobQueued?: (
    actionKey: string,
    payload: unknown,
    trackedSeq?: number,
  ) => void;
  getReadingHistoryCacheKey?: () => object;
};

type SharedRatingSession = {
  controller: ReturnType<typeof createReadingHistoryRatingController>;
  getOverrides: () => Record<number, number | null>;
  getPendingIds: () => Set<number>;
  reconcileHistoryIfChanged: (nextHistory: unknown) => void;
  setHandlers: (handlers: SharedRatingSessionHandlers) => void;
  subscribeState: (listener: RatingListener) => () => void;
  subscribeItemRating: (listener: ItemRatingListener) => () => void;
  subscribeItemSource: (listener: ItemSourceListener) => () => void;
  subscribeScoreRefresh: (listener: ScoreRefreshListener) => () => void;
};

const sessionMap = new WeakMap<object, SharedRatingSession>();

export function getSharedRatingSession(sessionKey: object): SharedRatingSession {
  const existing = sessionMap.get(sessionKey);
  if (existing) return existing;

  let overrides: Record<number, number | null> = {};
  let pendingIds = new Set<number>();
  let previousHistoryRef: unknown = null;
  let handlers: SharedRatingSessionHandlers = {
    getProfileHeaders: () => ({} as Record<string, string>),
    announceSuccess: (_message: string) => {},
    announceError: (_message: string) => {},
  };

  const stateListeners = new Set<RatingListener>();
  const itemListeners = new Set<ItemRatingListener>();
  const sourceListeners = new Set<ItemSourceListener>();
  const scoreRefreshListeners = new Set<ScoreRefreshListener>();

  const controller = createReadingHistoryRatingController({
    saveRating: async (id, nextRating) => {
      const mutationFence = handlers.beginScoreMutation?.("history-rating");
      try {
        const response = await fetch(`/api/reading-history/${id}`, {
          method: "PUT",
          headers: {
            "content-type": "application/json",
            ...handlers.getProfileHeaders(),
          },
          body: JSON.stringify({ rating: nextRating }),
        });
        const payload = (await response.json().catch(() => ({}))) as {
          item?: { rating?: number | null; source?: string };
          job_id?: string | null;
          message?: string;
          detail?: string;
        };
        if (!response.ok) {
          throw new Error(
            payloadErrorMessage(
              payload,
              "Rating could not be saved. Your change was reverted.",
            ),
          );
        }
        const savedRating =
          payload.item && "rating" in payload.item
            ? (payload.item.rating ?? null)
            : nextRating;
        const savedSource = payload.item?.source;
        const jobId = payload.job_id ?? null;
        handlers.onScoreJobQueued?.(
          "history-rating",
          payload,
          mutationFence?.seq,
        );
        return {
          rating: savedRating,
          ...(savedSource ? { source: savedSource } : {}),
          job_id: jobId,
        };
      } finally {
        mutationFence?.finish();
      }
    },
    onStateChange: (nextState) => {
      overrides = nextState.overrides;
      pendingIds = nextState.pendingIds;
      for (const listener of stateListeners) {
        listener({ overrides, pendingIds });
      }
    },
    onItemRatingChange: (id, rating) => {
      handlers.onItemRated?.(id, rating);
      const cacheKey = handlers.getReadingHistoryCacheKey?.();
      if (cacheKey) {
        markCachedReadingHistoryRating(cacheKey, id, rating);
      }
      for (const listener of itemListeners) {
        listener(id, rating);
      }
    },
    onCommittedSuccess: ({ id, title, rating, source }) => {
      const cacheKey = handlers.getReadingHistoryCacheKey?.();
      if (source) {
        if (cacheKey) {
          markCachedReadingHistorySource(cacheKey, id, source);
        }
        for (const listener of sourceListeners) {
          listener(id, source);
        }
      }
      handlers.announceSuccess(formatRatingConfirmation(title, rating));
      if (cacheKey) {
        markCachedReadingHistoryScoreRefreshNeeded(cacheKey);
      }
      for (const listener of scoreRefreshListeners) {
        listener();
      }
    },
    onRollbackError: ({
      id,
      serverMutatedBeforeFailure,
      committedSource,
      error,
    }) => {
      if (serverMutatedBeforeFailure) {
        const cacheKey = handlers.getReadingHistoryCacheKey?.();
        if (committedSource) {
          if (cacheKey) {
            markCachedReadingHistorySource(cacheKey, id, committedSource);
          }
          for (const listener of sourceListeners) {
            listener(id, committedSource);
          }
        }
        if (cacheKey) {
          markCachedReadingHistoryScoreRefreshNeeded(cacheKey);
        }
        for (const listener of scoreRefreshListeners) {
          listener();
        }
      }
      handlers.announceError(
        error instanceof Error
          ? error.message
          : "Rating could not be saved. Your change was reverted.",
      );
    },
    afterDomUpdate: () => tick(),
  });

  const session: SharedRatingSession = {
    controller,
    getOverrides: () => overrides,
    getPendingIds: () => pendingIds,
    reconcileHistoryIfChanged: (nextHistory) => {
      if (previousHistoryRef === nextHistory) return;
      previousHistoryRef = nextHistory;
      controller.reconcileServerHistory();
    },
    setHandlers: (nextHandlers) => {
      handlers = nextHandlers;
    },
    subscribeState: (listener) => {
      stateListeners.add(listener);
      listener({ overrides, pendingIds });
      return () => {
        stateListeners.delete(listener);
      };
    },
    subscribeItemRating: (listener) => {
      itemListeners.add(listener);
      return () => {
        itemListeners.delete(listener);
      };
    },
    subscribeItemSource: (listener) => {
      sourceListeners.add(listener);
      return () => {
        sourceListeners.delete(listener);
      };
    },
    subscribeScoreRefresh: (listener) => {
      scoreRefreshListeners.add(listener);
      return () => {
        scoreRefreshListeners.delete(listener);
      };
    },
  };

  sessionMap.set(sessionKey, session);
  return session;
}
