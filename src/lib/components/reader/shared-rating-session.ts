import { tick } from "svelte";
import { payloadErrorMessage } from "#lib/client-errors.js";
import {
  applyReadingHistoryDatePatch,
  createReadingHistoryDateController,
  formatDateConfirmation,
  formatLocalIsoDate,
  resolveBrowserTimeZone,
  type DateOverridePatch,
} from "#lib/reading-history-dates.js";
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

type CachedItemsListener = (items: ReadingHistoryItem[]) => void;

const readingHistoryCache = new WeakMap<object, CachedReadingHistoryEntry>();
const cacheItemListeners = new WeakMap<object, Set<CachedItemsListener>>();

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

export function notifyCachedReadingHistoryItems(cacheKey: object) {
  const entry = readingHistoryCache.get(cacheKey);
  const listeners = cacheItemListeners.get(cacheKey);
  if (!entry || !listeners) return;
  for (const listener of listeners) {
    listener(entry.items);
  }
}

export function subscribeCachedReadingHistoryItems(
  cacheKey: object,
  listener: CachedItemsListener,
): () => void {
  const entry = getOrCreateReadingHistoryCacheEntry(cacheKey);
  let listeners = cacheItemListeners.get(cacheKey);
  if (!listeners) {
    listeners = new Set();
    cacheItemListeners.set(cacheKey, listeners);
  }
  listeners.add(listener);
  listener(entry.items);
  return () => {
    listeners?.delete(listener);
  };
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
  notifyCachedReadingHistoryItems(cacheKey);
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
  notifyCachedReadingHistoryItems(cacheKey);
}

export function markCachedReadingHistoryDate(
  cacheKey: object,
  id: number,
  patch: DateOverridePatch,
) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry) return;
  entry.items = applyReadingHistoryDatePatch(entry.items, id, patch);
  notifyCachedReadingHistoryItems(cacheKey);
}

export function markCachedReadingHistoryScoreRefreshNeeded(cacheKey: object) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry || entry.state !== "ready" || entry.isPanelMounted) return;
  entry.needsScoreRefresh = true;
}

export function removeCachedReadingHistoryItem(cacheKey: object, id: number) {
  const entry = readingHistoryCache.get(cacheKey);
  if (!entry) return;
  const beforeLen = entry.items.length;
  entry.items = entry.items.filter((item) => item.id !== id);
  if (entry.items.length === beforeLen) return;
  if (entry.state === "ready" && !entry.isPanelMounted) {
    entry.needsScoreRefresh = true;
  }
  notifyCachedReadingHistoryItems(cacheKey);
}

type RatingListener = (state: {
  overrides: Record<number, number | null>;
  pendingIds: Set<number>;
}) => void;

type ItemRatingListener = (id: number, rating: number | null) => void;
type ItemSourceListener = (id: number, source: string) => void;
type ItemRemovedListener = (id: number) => void;
type ScoreRefreshListener = () => void;

type SharedRatingSession = {
  controller: ReturnType<typeof createReadingHistoryRatingController>;
  getOverrides: () => Record<number, number | null>;
  getPendingIds: () => Set<number>;
  reconcileHistoryIfChanged: (nextHistory: unknown) => void;
  notifyItemRemoved: (id: number) => void;
  setHandlers: (handlers: {
    getProfileHeaders: () => Record<string, string>;
    getCacheKey?: () => object;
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
  }) => void;
  subscribeState: (listener: RatingListener) => () => void;
  subscribeItemRating: (listener: ItemRatingListener) => () => void;
  subscribeItemSource: (listener: ItemSourceListener) => () => void;
  subscribeItemRemoved: (listener: ItemRemovedListener) => () => void;
  subscribeScoreRefresh: (listener: ScoreRefreshListener) => () => void;
};

const sessionMap = new WeakMap<object, SharedRatingSession>();

export function getSharedRatingSession(sessionKey: object): SharedRatingSession {
  const existing = sessionMap.get(sessionKey);
  if (existing) return existing;

  let overrides: Record<number, number | null> = {};
  let pendingIds = new Set<number>();
  let previousHistoryRef: unknown = null;
  const activeRatingCacheKeys = new Map<number, object>();
  let handlers: {
    getProfileHeaders: () => Record<string, string>;
    getCacheKey?: () => object;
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
  } = {
    getProfileHeaders: () => ({} as Record<string, string>),
    announceSuccess: (_message: string) => {},
    announceError: (_message: string) => {},
  };

  const stateListeners = new Set<RatingListener>();
  const itemListeners = new Set<ItemRatingListener>();
  const sourceListeners = new Set<ItemSourceListener>();
  const itemRemovedListeners = new Set<ItemRemovedListener>();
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
        handlers.onScoreJobQueued?.(
          "history-rating",
          payload,
          mutationFence?.seq,
        );
        const savedRating =
          payload.item && "rating" in payload.item
            ? (payload.item.rating ?? null)
            : nextRating;
        return {
          rating: savedRating,
          ...(payload.item?.source ? { source: payload.item.source } : {}),
          job_id: payload.job_id ?? null,
        };
      } finally {
        mutationFence?.finish();
      }
    },
    onStateChange: (nextState) => {
      overrides = nextState.overrides;
      pendingIds = nextState.pendingIds;
      for (const id of pendingIds) {
        if (!activeRatingCacheKeys.has(id)) {
          const cacheKey = handlers.getCacheKey?.();
          if (cacheKey) activeRatingCacheKeys.set(id, cacheKey);
        }
      }
      for (const id of [...activeRatingCacheKeys.keys()]) {
        if (!pendingIds.has(id)) {
          activeRatingCacheKeys.delete(id);
        }
      }
      for (const listener of stateListeners) {
        listener({ overrides, pendingIds });
      }
    },
    onItemRatingChange: (id, rating) => {
      const cacheKey = activeRatingCacheKeys.get(id) ?? handlers.getCacheKey?.();
      if (cacheKey) {
        markCachedReadingHistoryRating(cacheKey, id, rating);
      }
      handlers.onItemRated?.(id, rating);
      for (const listener of itemListeners) {
        listener(id, rating);
      }
    },
    onCommittedSuccess: ({ id, title, rating, source }) => {
      const cacheKey = activeRatingCacheKeys.get(id) ?? handlers.getCacheKey?.();
      if (source) {
        if (cacheKey) {
          markCachedReadingHistorySource(cacheKey, id, source);
        }
        for (const listener of sourceListeners) {
          listener(id, source);
        }
      }
      if (cacheKey) {
        markCachedReadingHistoryScoreRefreshNeeded(cacheKey);
      }
      handlers.announceSuccess(formatRatingConfirmation(title, rating));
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
        const cacheKey =
          activeRatingCacheKeys.get(id) ?? handlers.getCacheKey?.();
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
    notifyItemRemoved: (id) => {
      if (id in overrides) {
        const nextOverrides = { ...overrides };
        delete nextOverrides[id];
        overrides = nextOverrides;
        for (const listener of stateListeners) {
          listener({ overrides, pendingIds });
        }
      }
      for (const listener of itemRemovedListeners) {
        listener(id);
      }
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
    subscribeItemRemoved: (listener) => {
      itemRemovedListeners.add(listener);
      return () => {
        itemRemovedListeners.delete(listener);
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

type DateListener = (state: {
  overrides: Record<number, DateOverridePatch>;
  pendingIds: Set<number>;
}) => void;

type ItemDateListener = (id: number, patch: DateOverridePatch) => void;
type DateCommittedListener = (result: {
  id: number;
  title: string;
  read_at: string | null;
  source?: string;
}) => void;

type SharedDateSession = {
  controller: ReturnType<typeof createReadingHistoryDateController>;
  getOverrides: () => Record<number, DateOverridePatch>;
  getPendingIds: () => Set<number>;
  reconcileHistoryIfChanged: (nextHistory: unknown) => void;
  setHandlers: (handlers: {
    getProfileHeaders: () => Record<string, string>;
    getCacheKey?: () => object;
    getBrowserTimeZone: () => string;
    refreshLocalToday: () => string;
    announceSuccess: (message: string) => void;
    announceError: (message: string) => void;
    onItemDateChanged?: (id: number, patch: DateOverridePatch) => void;
    beginScoreMutation?: (actionKey: string) => {
      seq: number;
      finish: () => void;
    };
    onScoreJobQueued?: (
      actionKey: string,
      payload: unknown,
      trackedSeq?: number,
    ) => void;
  }) => void;
  subscribeState: (listener: DateListener) => () => void;
  subscribeItemDate: (listener: ItemDateListener) => () => void;
  subscribeCommitted: (listener: DateCommittedListener) => () => void;
  subscribeScoreRefresh: (listener: ScoreRefreshListener) => () => void;
};

const dateSessionMap = new WeakMap<object, SharedDateSession>();

export function getSharedDateSession(sessionKey: object): SharedDateSession {
  const existing = dateSessionMap.get(sessionKey);
  if (existing) return existing;

  let overrides: Record<number, DateOverridePatch> = {};
  let pendingIds = new Set<number>();
  let hasInitializedHistoryRef = false;
  let previousHistoryRef: unknown = null;
  const activeDateCacheKeys = new Map<number, object>();
  let handlers: {
    getProfileHeaders: () => Record<string, string>;
    getCacheKey?: () => object;
    getBrowserTimeZone: () => string;
    refreshLocalToday: () => string;
    announceSuccess: (message: string) => void;
    announceError: (message: string) => void;
    onItemDateChanged?: (id: number, patch: DateOverridePatch) => void;
    beginScoreMutation?: (actionKey: string) => {
      seq: number;
      finish: () => void;
    };
    onScoreJobQueued?: (
      actionKey: string,
      payload: unknown,
      trackedSeq?: number,
    ) => void;
  } = {
    getProfileHeaders: () => ({} as Record<string, string>),
    getBrowserTimeZone: () => resolveBrowserTimeZone(),
    refreshLocalToday: () => formatLocalIsoDate(),
    announceSuccess: (_message: string) => {},
    announceError: (_message: string) => {},
  };

  const stateListeners = new Set<DateListener>();
  const itemListeners = new Set<ItemDateListener>();
  const committedListeners = new Set<DateCommittedListener>();
  const scoreRefreshListeners = new Set<ScoreRefreshListener>();

  const controller = createReadingHistoryDateController({
    saveDate: async (id, nextReadAt) => {
      const mutationFence = handlers.beginScoreMutation?.("history-date");
      try {
        handlers.refreshLocalToday();
        const tz = handlers.getBrowserTimeZone() || resolveBrowserTimeZone();
        const response = await fetch(`/api/reading-history/${id}`, {
          method: "PUT",
          headers: {
            "content-type": "application/json",
            ...handlers.getProfileHeaders(),
          },
          body: JSON.stringify({
            read_at: nextReadAt,
            ...(tz ? { timezone: tz } : {}),
          }),
        });
        const payload = (await response.json().catch(() => ({}))) as {
          item?: Partial<ReadingHistoryItem> & { id: number };
          job_id?: string | null;
          message?: string;
          detail?: string;
        };
        if (!response.ok) {
          throw new Error(
            payloadErrorMessage(payload, "Completion date could not be saved."),
          );
        }
        handlers.onScoreJobQueued?.(
          "history-date",
          payload,
          mutationFence?.seq,
        );
        const committed = payload.item;
        return {
          read_at:
            committed && "read_at" in committed
              ? (committed.read_at ?? null)
              : nextReadAt,
          ...(committed?.source ? { source: committed.source } : {}),
        };
      } finally {
        mutationFence?.finish();
      }
    },
    onStateChange: (nextState) => {
      overrides = nextState.overrides;
      pendingIds = nextState.pendingIds;
      for (const id of pendingIds) {
        if (!activeDateCacheKeys.has(id)) {
          const cacheKey = handlers.getCacheKey?.();
          if (cacheKey) activeDateCacheKeys.set(id, cacheKey);
        }
      }
      for (const id of [...activeDateCacheKeys.keys()]) {
        if (!pendingIds.has(id)) {
          activeDateCacheKeys.delete(id);
        }
      }
      for (const listener of stateListeners) {
        listener({ overrides, pendingIds });
      }
    },
    onItemDateChange: (id, patch) => {
      const cacheKey = activeDateCacheKeys.get(id) ?? handlers.getCacheKey?.();
      if (cacheKey) {
        markCachedReadingHistoryDate(cacheKey, id, patch);
      }
      handlers.onItemDateChanged?.(id, patch);
      for (const listener of itemListeners) {
        listener(id, patch);
      }
    },
    onCommittedSuccess: (result) => {
      const cacheKey =
        activeDateCacheKeys.get(result.id) ?? handlers.getCacheKey?.();
      if (cacheKey) {
        markCachedReadingHistoryScoreRefreshNeeded(cacheKey);
      }
      for (const listener of committedListeners) {
        listener(result);
      }
      handlers.announceSuccess(
        formatDateConfirmation(result.title, result.read_at),
      );
      for (const listener of scoreRefreshListeners) {
        listener();
      }
    },
    onRollbackError: ({ id, serverMutatedBeforeFailure, error }) => {
      if (serverMutatedBeforeFailure) {
        const cacheKey = activeDateCacheKeys.get(id) ?? handlers.getCacheKey?.();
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
          : "Completion date could not be saved. Your change was reverted.",
      );
    },
    afterDomUpdate: () => tick(),
  });

  const session: SharedDateSession = {
    controller,
    getOverrides: () => overrides,
    getPendingIds: () => pendingIds,
    reconcileHistoryIfChanged: (nextHistory) => {
      if (!hasInitializedHistoryRef) {
        hasInitializedHistoryRef = true;
        previousHistoryRef = nextHistory;
        return;
      }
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
    subscribeItemDate: (listener) => {
      itemListeners.add(listener);
      return () => {
        itemListeners.delete(listener);
      };
    },
    subscribeCommitted: (listener) => {
      committedListeners.add(listener);
      return () => {
        committedListeners.delete(listener);
      };
    },
    subscribeScoreRefresh: (listener) => {
      scoreRefreshListeners.add(listener);
      return () => {
        scoreRefreshListeners.delete(listener);
      };
    },
  };

  dateSessionMap.set(sessionKey, session);
  return session;
}
