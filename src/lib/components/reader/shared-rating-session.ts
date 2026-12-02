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
type ScoreRefreshListener = () => void;

type SharedRatingSession = {
  controller: ReturnType<typeof createReadingHistoryRatingController>;
  getOverrides: () => Record<number, number | null>;
  getPendingIds: () => Set<number>;
  reconcileHistoryIfChanged: (nextHistory: unknown) => void;
  setHandlers: (handlers: {
    getProfileHeaders: () => Record<string, string>;
    announceSuccess: (message: string) => void;
    announceError: (message: string) => void;
    onItemRated?: (id: number, rating: number | null) => void;
    onHistoryEditCommitted?: (jobId: string | null) => void;
  }) => void;
  subscribeState: (listener: RatingListener) => () => void;
  subscribeItemRating: (listener: ItemRatingListener) => () => void;
  subscribeScoreRefresh: (listener: ScoreRefreshListener) => () => void;
};

const sessionMap = new WeakMap<object, SharedRatingSession>();

export function getSharedRatingSession(sessionKey: object): SharedRatingSession {
  const existing = sessionMap.get(sessionKey);
  if (existing) return existing;

  let overrides: Record<number, number | null> = {};
  let pendingIds = new Set<number>();
  let previousHistoryRef: unknown = null;
  let latestRatingJobId: string | null = null;
  let handlers: {
    getProfileHeaders: () => Record<string, string>;
    announceSuccess: (message: string) => void;
    announceError: (message: string) => void;
    onItemRated?: (id: number, rating: number | null) => void;
    onHistoryEditCommitted?: (jobId: string | null) => void;
  } = {
    getProfileHeaders: () => ({} as Record<string, string>),
    announceSuccess: (_message: string) => {},
    announceError: (_message: string) => {},
  };

  const stateListeners = new Set<RatingListener>();
  const itemListeners = new Set<ItemRatingListener>();
  const scoreRefreshListeners = new Set<ScoreRefreshListener>();

  const controller = createReadingHistoryRatingController({
    saveRating: async (id, nextRating) => {
      const response = await fetch(`/api/reading-history/${id}`, {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...handlers.getProfileHeaders(),
        },
        body: JSON.stringify({ rating: nextRating }),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        item?: { rating?: number | null };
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
      latestRatingJobId =
        typeof payload.job_id === "string" && payload.job_id
          ? payload.job_id
          : null;
      return payload.item && "rating" in payload.item
        ? (payload.item.rating ?? null)
        : nextRating;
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
      for (const listener of itemListeners) {
        listener(id, rating);
      }
    },
    onCommittedSuccess: ({ title, rating }) => {
      handlers.announceSuccess(formatRatingConfirmation(title, rating));
      const jobId = latestRatingJobId;
      latestRatingJobId = null;
      if (handlers.onHistoryEditCommitted) {
        handlers.onHistoryEditCommitted(jobId);
      } else {
        for (const listener of scoreRefreshListeners) {
          listener();
        }
      }
    },
    onRollbackError: ({ serverMutatedBeforeFailure, error }) => {
      const jobId = latestRatingJobId;
      latestRatingJobId = null;
      if (serverMutatedBeforeFailure) {
        if (handlers.onHistoryEditCommitted) {
          handlers.onHistoryEditCommitted(jobId);
        } else {
          for (const listener of scoreRefreshListeners) {
            listener();
          }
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
