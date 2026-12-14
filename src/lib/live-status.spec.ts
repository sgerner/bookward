import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  LIVE_STATUS_DEBOUNCE_MS,
  createLiveStatusController,
  formatLibrarrSearchStatus,
  formatLlmCatalogStatus,
  formatReadingHistoryStatus,
  formatRecommendationStatus,
  formatUndoBannerStatus,
} from "./live-status";

describe("live status controller", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("suppresses initial mount announcements by default so tab switches stay silent", () => {
    const onAnnounce = vi.fn();
    const controller = createLiveStatusController({ onAnnounce });

    controller.update("Showing 8 recommendations.");
    vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS * 2);

    expect(onAnnounce).not.toHaveBeenCalled();
    controller.destroy();
  });

  it("debounces rapid filter updates by 300 ms and announces only the settled count", () => {
    const onAnnounce = vi.fn();
    const controller = createLiveStatusController({ onAnnounce });

    controller.update("Showing 8 recommendations.");
    controller.update("5 recommendations match these filters.");
    vi.advanceTimersByTime(150);
    controller.update("2 recommendations match these filters.");
    vi.advanceTimersByTime(150);
    controller.update("No books match these filters.");

    expect(onAnnounce).not.toHaveBeenCalled();

    vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS - 1);
    expect(onAnnounce).not.toHaveBeenCalled();

    vi.advanceTimersByTime(1);
    expect(onAnnounce).toHaveBeenCalledTimes(1);
    expect(onAnnounce).toHaveBeenCalledWith("No books match these filters.");
    controller.destroy();
  });

  it("delivers load completions immediately and cancels pending debounced updates", () => {
    const onAnnounce = vi.fn();
    const controller = createLiveStatusController({ onAnnounce });

    controller.update("");
    controller.update("Searching Librarr… 1 match so far.");
    vi.advanceTimersByTime(100);

    controller.update("Found 4 audiobook results.", { immediate: true });
    expect(onAnnounce).toHaveBeenCalledTimes(1);
    expect(onAnnounce).toHaveBeenCalledWith("Found 4 audiobook results.");

    vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS * 2);
    expect(onAnnounce).toHaveBeenCalledTimes(1);
    controller.destroy();
  });

  it("resets baseline silently when contextKey changes across views", () => {
    const onAnnounce = vi.fn();
    const controller = createLiveStatusController({ onAnnounce });

    controller.update("Showing 8 of more recommendations.", {
      contextKey: "discover",
    });
    controller.update("Showing 16 of more recommendations.", {
      contextKey: "discover",
      immediate: true,
    });
    expect(onAnnounce).toHaveBeenCalledTimes(1);

    onAnnounce.mockClear();
    controller.update("3 books on your shortlist.", {
      contextKey: "saved",
      immediate: true,
    });
    vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS * 2);
    // Clears previous view's live-region text to "" without announcing the new view's baseline count
    expect(onAnnounce).toHaveBeenCalledTimes(1);
    expect(onAnnounce).toHaveBeenCalledWith("");

    onAnnounce.mockClear();
    controller.update("1 of 3 shortlist books match.", {
      contextKey: "saved",
    });
    vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS);
    expect(onAnnounce).toHaveBeenCalledTimes(1);
    expect(onAnnounce).toHaveBeenCalledWith("1 of 3 shortlist books match.");
    controller.destroy();
  });

  it("suppresses reactive updates and cancels pending timers while paused during view transitions", () => {
    const onAnnounce = vi.fn();
    const controller = createLiveStatusController({ onAnnounce });

    controller.update("Showing 8 recommendations.", { contextKey: "discover" });
    controller.update("4 recommendations match these filters.", {
      contextKey: "discover",
    });
    vi.advanceTimersByTime(100);

    controller.update("No books match these filters.", {
      contextKey: "discover",
      paused: true,
      immediate: true,
    });
    vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS * 2);
    expect(onAnnounce).not.toHaveBeenCalled();
    controller.destroy();
  });

  it("announces initial mount asynchronously when announceOnMount is enabled for modal dialogs", () => {
    const onAnnounce = vi.fn();
    const controller = createLiveStatusController({
      onAnnounce,
      announceOnMount: true,
    });

    controller.update("Searching Librarr…", { immediate: true });
    expect(onAnnounce).not.toHaveBeenCalled();

    vi.advanceTimersByTime(0);
    expect(onAnnounce).toHaveBeenCalledTimes(1);
    expect(onAnnounce).toHaveBeenCalledWith("Searching Librarr…");

    controller.update("No ebook results found. Try a title, author, or a shorter search.", {
      immediate: true,
    });
    expect(onAnnounce).toHaveBeenCalledTimes(2);
    expect(onAnnounce).toHaveBeenLastCalledWith(
      "No ebook results found. Try a title, author, or a shorter search.",
    );
    controller.destroy();
  });

  it("clears and re-announces identical Undo messages across consecutive contextKey updates when announceOnMount is true", () => {
    const onAnnounce = vi.fn();
    const controller = createLiveStatusController({
      onAnnounce,
      announceOnMount: true,
    });

    // Initial pre-mounted empty state before any triage decision
    controller.update("", { contextKey: undefined, immediate: true });
    expect(onAnnounce).not.toHaveBeenCalled();

    // First Pass decision mounts undo-101
    controller.update("Book passed. Undo pass is available.", {
      contextKey: "undo-101",
      immediate: true,
    });
    expect(onAnnounce).not.toHaveBeenCalled();
    vi.advanceTimersByTime(0);
    expect(onAnnounce).toHaveBeenCalledTimes(1);
    expect(onAnnounce).toHaveBeenLastCalledWith(
      "Book passed. Undo pass is available.",
    );

    // Consecutive Pass decision mounts undo-102 with the exact same text
    onAnnounce.mockClear();
    controller.update("Book passed. Undo pass is available.", {
      contextKey: "undo-102",
      immediate: true,
    });
    // Synchronously clears "" so AT detects the subsequent identical string
    expect(onAnnounce).toHaveBeenCalledTimes(1);
    expect(onAnnounce).toHaveBeenCalledWith("");

    vi.advanceTimersByTime(0);
    expect(onAnnounce).toHaveBeenCalledTimes(2);
    expect(onAnnounce).toHaveBeenLastCalledWith(
      "Book passed. Undo pass is available.",
    );

    // Dismissing or consuming Undo clears the live region immediately
    onAnnounce.mockClear();
    controller.update("", { contextKey: undefined, immediate: true });
    expect(onAnnounce).toHaveBeenCalledTimes(1);
    expect(onAnnounce).toHaveBeenCalledWith("");

    controller.destroy();
  });

  it("clears empty messages immediately and cancels pending timers on destroy", () => {
    const onAnnounce = vi.fn();
    const controller = createLiveStatusController({ onAnnounce });

    controller.update("");
    controller.update("Copied to clipboard.", { immediate: true });
    expect(onAnnounce).toHaveBeenCalledWith("Copied to clipboard.");

    controller.update("");
    expect(onAnnounce).toHaveBeenLastCalledWith("");

    controller.update("Pending update");
    controller.destroy();
    vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS * 2);
    expect(onAnnounce).toHaveBeenCalledTimes(2);
  });
});

describe("status message formatters", () => {
  it("formats Discover, Shortlist, and Past Decisions counts, loading, error, and empty states", () => {
    expect(
      formatRecommendationStatus({
        view: "discover",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 0,
        hasActiveFilter: true,
        decisionFilter: "all",
        digestVisible: false,
        discoverHasMore: false,
        loading: true,
      }),
    ).toBe("Searching recommendations…");

    expect(
      formatRecommendationStatus({
        view: "decisions",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 0,
        hasActiveFilter: true,
        decisionFilter: "all",
        digestVisible: false,
        discoverHasMore: false,
        loading: true,
      }),
    ).toBe("Loading past decisions…");

    expect(
      formatRecommendationStatus({
        view: "discover",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 0,
        hasActiveFilter: true,
        decisionFilter: "all",
        digestVisible: false,
        discoverHasMore: false,
        hasError: true,
      }),
    ).toBe("");

    expect(
      formatRecommendationStatus({
        view: "discover",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 0,
        hasActiveFilter: false,
        decisionFilter: "all",
        digestVisible: false,
        digestRequested: true,
        discoverHasMore: false,
      }),
    ).toBe("No unread digest picks left.");

    expect(
      formatRecommendationStatus({
        view: "discover",
        visibleCount: 3,
        matchedCount: 3,
        shortlistTotalCount: 0,
        totalDecisionCount: 0,
        hasActiveFilter: true,
        decisionFilter: "all",
        digestVisible: false,
        discoverHasMore: false,
      }),
    ).toBe("3 recommendations match these filters.");

    expect(
      formatRecommendationStatus({
        view: "discover",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 0,
        hasActiveFilter: true,
        decisionFilter: "all",
        digestVisible: false,
        discoverHasMore: false,
      }),
    ).toBe("No books match these filters.");

    expect(
      formatRecommendationStatus({
        view: "saved",
        visibleCount: 1,
        matchedCount: 1,
        shortlistTotalCount: 4,
        totalDecisionCount: 0,
        hasActiveFilter: true,
        decisionFilter: "all",
        digestVisible: false,
        discoverHasMore: false,
      }),
    ).toBe("Showing 1 of 4 shortlist books.");

    expect(
      formatRecommendationStatus({
        view: "decisions",
        visibleCount: 2,
        matchedCount: 2,
        shortlistTotalCount: 0,
        totalDecisionCount: 5,
        hasActiveFilter: false,
        decisionFilter: "rejected",
        digestVisible: false,
        discoverHasMore: false,
      }),
    ).toBe("Showing 2 of 5 past decisions.");

    expect(
      formatRecommendationStatus({
        view: "decisions",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 4,
        hasActiveFilter: false,
        decisionFilter: "maybe_later",
        digestVisible: false,
        discoverHasMore: false,
      }),
    ).toBe("No deferred books.");

    expect(
      formatRecommendationStatus({
        view: "decisions",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 4,
        hasActiveFilter: false,
        decisionFilter: "rejected",
        digestVisible: false,
        discoverHasMore: false,
      }),
    ).toBe("No passed books.");

    expect(
      formatRecommendationStatus({
        view: "discover",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 0,
        hasActiveFilter: false,
        decisionFilter: "all",
        digestVisible: false,
        discoverHasMore: false,
        emptyDiscoverState: "preparing_scan",
      }),
    ).toBe("Scanning book feeds in the background.");

    expect(
      formatRecommendationStatus({
        view: "discover",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 0,
        hasActiveFilter: false,
        decisionFilter: "all",
        digestVisible: false,
        discoverHasMore: false,
        emptyDiscoverState: "preparing_score",
      }),
    ).toBe("Preparing recommendations in the background.");

    expect(
      formatRecommendationStatus({
        view: "discover",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 0,
        totalDecisionCount: 0,
        hasActiveFilter: false,
        decisionFilter: "all",
        digestVisible: false,
        discoverHasMore: false,
        emptyDiscoverState: "cold_start",
      }),
    ).toBe(
      "No recommendations yet. Import reading history in Settings or manage sources to get started.",
    );

    expect(
      formatRecommendationStatus({
        view: "discover",
        visibleCount: 0,
        matchedCount: 0,
        shortlistTotalCount: 1,
        totalDecisionCount: 0,
        hasActiveFilter: false,
        decisionFilter: "all",
        digestVisible: false,
        discoverHasMore: false,
        emptyDiscoverState: "caught_up",
      }),
    ).toBe("You are all caught up.");
  });

  it("formats Reading History loading, counts, and filtered zero-match states", () => {
    expect(
      formatReadingHistoryStatus({
        state: "loading",
        visibleCount: 0,
        matchedCount: 0,
        hasActiveFilter: false,
      }),
    ).toBe("Loading your read books…");

    expect(
      formatReadingHistoryStatus({
        state: "ready",
        visibleCount: 12,
        matchedCount: 12,
        hasActiveFilter: false,
      }),
    ).toBe("Showing 12 of 12 books.");

    expect(
      formatReadingHistoryStatus({
        state: "ready",
        visibleCount: 0,
        matchedCount: 0,
        hasActiveFilter: true,
      }),
    ).toBe(
      "No read books match these filters. Change the search, rating, or source filter to see more books.",
    );

    expect(
      formatReadingHistoryStatus({
        state: "ready",
        visibleCount: 0,
        matchedCount: 0,
        hasActiveFilter: false,
      }),
    ).toBe(
      "No read books yet. Import a CSV or TSV export from Goodreads, StoryGraph, BookWyrm, Calibre, Open Library, OpenReads, or LibraryThing—or a Goodreads read-shelf feed—in Settings to see your reading history here.",
    );
  });

  it("formats models.dev catalog loads and provider/model filter counts", () => {
    expect(
      formatLlmCatalogStatus({
        loaded: true,
        loading: false,
        hasError: false,
        totalProviders: 24,
        matchedProviders: 24,
        providerQuery: "",
        selectedProviderName: null,
        totalModels: 0,
        matchedModels: 0,
        modelQuery: "",
        activeFilter: "none",
      }),
    ).toBe("Loaded 24 providers from models.dev.");

    expect(
      formatLlmCatalogStatus({
        loaded: true,
        loading: false,
        hasError: false,
        totalProviders: 24,
        matchedProviders: 0,
        providerQuery: "none",
        selectedProviderName: null,
        totalModels: 0,
        matchedModels: 0,
        modelQuery: "",
        activeFilter: "provider",
      }),
    ).toBe('No providers match "none".');

    expect(
      formatLlmCatalogStatus({
        loaded: true,
        loading: false,
        hasError: false,
        totalProviders: 24,
        matchedProviders: 24,
        providerQuery: "",
        selectedProviderName: "OpenAI",
        totalModels: 8,
        matchedModels: 2,
        modelQuery: "gpt",
        activeFilter: "model",
      }),
    ).toBe("2 of 8 models match for OpenAI.");
  });

  it("formats Librarr search initial, populated, and zero-result states", () => {
    expect(
      formatLibrarrSearchStatus({
        state: "searching",
        resultCount: 0,
        mediaType: "audiobook",
      }),
    ).toBe("Searching Librarr…");

    expect(
      formatLibrarrSearchStatus({
        state: "ready",
        resultCount: 3,
        mediaType: "audiobook",
      }),
    ).toBe("Found 3 audiobook results.");

    expect(
      formatLibrarrSearchStatus({
        state: "ready",
        resultCount: 0,
        mediaType: "ebook",
      }),
    ).toBe("No ebook results found. Try a title, author, or a shorter search.");

    expect(
      formatLibrarrSearchStatus({
        state: "error",
        resultCount: 0,
        mediaType: "ebook",
      }),
    ).toBe("");

    expect(
      formatLibrarrSearchStatus({
        state: "error",
        resultCount: 0,
        mediaType: "ebook",
        errorMessage: "Enter at least two characters.",
      }),
    ).toBe("Enter at least two characters.");
  });

  it("formats Undo banner status with undo_label availability across decide and shortlistBulk payloads", () => {
    expect(formatUndoBannerStatus(null)).toBe("");
    expect(formatUndoBannerStatus(undefined)).toBe("");
    expect(formatUndoBannerStatus({ message: "   ", undo_label: "pass" })).toBe("");

    expect(
      formatUndoBannerStatus({
        message: "Book saved to your shortlist.",
        undo_label: "shortlist",
      }),
    ).toBe("Book saved to your shortlist. Undo shortlist is available.");

    expect(
      formatUndoBannerStatus({
        message: "Book passed.",
        undo_label: "pass",
      }),
    ).toBe("Book passed. Undo pass is available.");

    expect(
      formatUndoBannerStatus({
        message: "Saved for maybe later.",
        undo_label: "maybe later",
      }),
    ).toBe("Saved for maybe later. Undo maybe later is available.");

    expect(
      formatUndoBannerStatus({
        message: "Book returned to Discover.",
        undo_label: "return to Discover",
      }),
    ).toBe("Book returned to Discover. Undo return to Discover is available.");

    expect(
      formatUndoBannerStatus({
        message: "Added 3 high-match books to your shortlist.",
        undo_label: "shortlist for 3 books",
      }),
    ).toBe(
      "Added 3 high-match books to your shortlist. Undo shortlist for 3 books is available.",
    );

    // Normalizes missing sentence punctuation and omitted undo_label gracefully
    expect(
      formatUndoBannerStatus({
        message: "Added 1 high-match book to your shortlist",
        undo_label: "shortlist",
      }),
    ).toBe("Added 1 high-match book to your shortlist. Undo shortlist is available.");

    expect(
      formatUndoBannerStatus({
        message: "Decision saved.",
        undo_label: null,
      }),
    ).toBe("Decision saved. Undo is available.");
  });

  it("announces Reading History Load more books and filter count updates once without duplicate announcements when scores arrive", () => {
    vi.useFakeTimers();
    try {
      const onAnnounce = vi.fn();
      const controller = createLiveStatusController({ onAnnounce });

      // Initial mount at 30 visible of 500 read books is silent.
      controller.update(
        formatReadingHistoryStatus({
          state: "ready",
          visibleCount: 30,
          matchedCount: 500,
          hasActiveFilter: false,
        }),
        { contextKey: "decisions:read" },
      );
      vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS * 2);
      expect(onAnnounce).not.toHaveBeenCalled();

      // Async scores arriving for the initial 30 cards do not alter status text or announce.
      controller.update(
        formatReadingHistoryStatus({
          state: "ready",
          visibleCount: 30,
          matchedCount: 500,
          hasActiveFilter: false,
        }),
        { contextKey: "decisions:read" },
      );
      vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS * 2);
      expect(onAnnounce).not.toHaveBeenCalled();

      // Clicking "Load more books" (+30 -> 60 visible) announces immediately once.
      controller.update(
        formatReadingHistoryStatus({
          state: "ready",
          visibleCount: 60,
          matchedCount: 500,
          hasActiveFilter: false,
        }),
        { contextKey: "decisions:read", immediate: true },
      );
      expect(onAnnounce).toHaveBeenCalledTimes(1);
      expect(onAnnounce).toHaveBeenLastCalledWith("Showing 60 of 500 books.");

      // Subsequent async score patch for cards 31..60 keeps the same message and stays silent.
      controller.update(
        formatReadingHistoryStatus({
          state: "ready",
          visibleCount: 60,
          matchedCount: 500,
          hasActiveFilter: false,
        }),
        { contextKey: "decisions:read" },
      );
      vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS * 2);
      expect(onAnnounce).toHaveBeenCalledTimes(1);

      // Changing search/rating/source filter announces settled count once, unaffected by score completion.
      controller.update(
        formatReadingHistoryStatus({
          state: "ready",
          visibleCount: 14,
          matchedCount: 14,
          hasActiveFilter: true,
        }),
        { contextKey: "decisions:read" },
      );
      vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS);
      expect(onAnnounce).toHaveBeenCalledTimes(2);
      expect(onAnnounce).toHaveBeenLastCalledWith("Showing 14 of 14 books.");

      controller.update(
        formatReadingHistoryStatus({
          state: "ready",
          visibleCount: 14,
          matchedCount: 14,
          hasActiveFilter: true,
        }),
        { contextKey: "decisions:read" },
      );
      vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS * 2);
      expect(onAnnounce).toHaveBeenCalledTimes(2);

      controller.destroy();
    } finally {
      vi.useRealTimers();
    }
  });

  it("formats accessible loading status messages while unhydrated slices are hydrating", () => {
    const base = {
      visibleCount: 0,
      matchedCount: 0,
      shortlistTotalCount: 0,
      totalDecisionCount: 0,
      hasActiveFilter: false,
      decisionFilter: "all",
      digestVisible: false,
      discoverHasMore: false,
    } as const;

    expect(
      formatRecommendationStatus({
        ...base,
        view: "discover",
        hydrating: true,
      }),
    ).toBe("Loading recommendations…");

    expect(
      formatRecommendationStatus({
        ...base,
        view: "saved",
        hydrating: true,
      }),
    ).toBe("Loading your shortlist…");

    expect(
      formatRecommendationStatus({
        ...base,
        view: "decisions",
        hydrating: true,
      }),
    ).toBe("Loading past decisions…");

    expect(
      formatRecommendationStatus({
        ...base,
        view: "saved",
        hydrating: true,
        hasError: true,
      }),
    ).toBe("");
  });

  it("announces continuation messages instead of false empty states when discoverHasMore or decisionsHasMore is true", () => {
    const base = {
      visibleCount: 0,
      matchedCount: 0,
      shortlistTotalCount: 2,
      totalDecisionCount: 24,
      hasActiveFilter: false,
      decisionFilter: "all",
      digestVisible: false,
      discoverHasMore: false,
      decisionsHasMore: false,
    } as const;

    expect(
      formatRecommendationStatus({
        ...base,
        view: "discover",
        discoverHasMore: true,
      }),
    ).toBe("More recommendations are available.");

    expect(
      formatRecommendationStatus({
        ...base,
        view: "discover",
        hasActiveFilter: true,
        discoverHasMore: true,
      }),
    ).toBe("More matching recommendations are available.");

    expect(
      formatRecommendationStatus({
        ...base,
        view: "discover",
        digestVisible: true,
        digestRequested: false,
        discoverHasMore: true,
      }),
    ).toBe("No digest picks yet.");

    expect(
      formatRecommendationStatus({
        ...base,
        view: "discover",
        digestVisible: true,
        digestRequested: false,
        discoverHasMore: false,
      }),
    ).toBe("No digest picks yet.");

    expect(
      formatRecommendationStatus({
        ...base,
        view: "discover",
        digestVisible: true,
        digestRequested: true,
        discoverHasMore: true,
      }),
    ).toBe("No unread digest picks left.");

    expect(
      formatRecommendationStatus({
        ...base,
        view: "discover",
        discoverHasMore: true,
        loading: true,
      }),
    ).toBe("Loading recommendations…");

    expect(
      formatRecommendationStatus({
        ...base,
        view: "discover",
        discoverHasMore: true,
        hasError: true,
      }),
    ).toBe("");

    expect(
      formatRecommendationStatus({
        ...base,
        view: "decisions",
        decisionFilter: "all",
        decisionsHasMore: true,
      }),
    ).toBe("More past decisions are available.");

    expect(
      formatRecommendationStatus({
        ...base,
        view: "decisions",
        decisionFilter: "maybe_later",
        decisionsHasMore: true,
      }),
    ).toBe("More deferred books are available.");

    expect(
      formatRecommendationStatus({
        ...base,
        view: "decisions",
        decisionFilter: "rejected",
        decisionsHasMore: true,
      }),
    ).toBe("More passed books are available.");

    expect(
      formatRecommendationStatus({
        ...base,
        view: "decisions",
        decisionFilter: "maybe_later",
        hasActiveFilter: true,
        decisionsHasMore: true,
      }),
    ).toBe("More matching past decisions are available.");

    expect(
      formatRecommendationStatus({
        ...base,
        view: "decisions",
        decisionsHasMore: true,
        hasError: true,
      }),
    ).toBe("");

    // Shortlist empty states remain isolated from background Discover/History hasMore flags.
    expect(
      formatRecommendationStatus({
        ...base,
        view: "saved",
        shortlistTotalCount: 0,
        discoverHasMore: true,
        decisionsHasMore: true,
      }),
    ).toBe("Your shortlist is empty.");

    expect(
      formatRecommendationStatus({
        ...base,
        view: "saved",
        shortlistTotalCount: 3,
        hasActiveFilter: true,
        discoverHasMore: true,
        decisionsHasMore: true,
      }),
    ).toBe("No shortlist books match these filters.");
  });

  it("formats imported DNF counts, combined counts, loading, error, and filtered zero-match states", () => {
    const base = {
      view: "decisions",
      decisionFilter: "dnf",
      visibleCount: 0,
      matchedCount: 0,
      shortlistTotalCount: 0,
      totalDecisionCount: 0,
      hasActiveFilter: false,
      digestVisible: false,
      discoverHasMore: false,
      decisionsHasMore: false,
    } as const;

    // Imported-only counts (singular and plural)
    expect(
      formatRecommendationStatus({
        ...base,
        importedDnfCount: 1,
      }),
    ).toBe("Showing 1 imported did not finish book.");

    expect(
      formatRecommendationStatus({
        ...base,
        importedDnfCount: 3,
      }),
    ).toBe("Showing 3 imported did not finish books.");

    // Imported-only while a filter is active still announces visible imported matches
    expect(
      formatRecommendationStatus({
        ...base,
        hasActiveFilter: true,
        importedDnfCount: 2,
      }),
    ).toBe("Showing 2 imported did not finish books.");

    // Combined local + imported counts
    expect(
      formatRecommendationStatus({
        ...base,
        visibleCount: 2,
        matchedCount: 2,
        totalDecisionCount: 5,
        importedDnfCount: 3,
      }),
    ).toBe("Showing 2 of 5 past decisions and 3 imported did not finish books.");

    expect(
      formatRecommendationStatus({
        ...base,
        visibleCount: 1,
        matchedCount: 1,
        totalDecisionCount: 0,
        importedDnfCount: 1,
      }),
    ).toBe("Showing 1 past decision and 1 imported did not finish book.");

    // Loading state when no local DNF books matched
    expect(
      formatRecommendationStatus({
        ...base,
        importedDnfLoading: true,
        importedDnfCount: 2,
      }),
    ).toBe("Loading imported did not finish books…");

    // Error state suppresses false empty announcement when no local DNF books matched
    expect(
      formatRecommendationStatus({
        ...base,
        importedDnfError: true,
        importedDnfCount: 2,
      }),
    ).toBe("");

    // When local DNF books exist and imported shelf is loading or errored, omit imported count
    expect(
      formatRecommendationStatus({
        ...base,
        visibleCount: 2,
        matchedCount: 2,
        totalDecisionCount: 5,
        importedDnfCount: 3,
        importedDnfLoading: true,
      }),
    ).toBe("Showing 2 of 5 past decisions.");

    expect(
      formatRecommendationStatus({
        ...base,
        visibleCount: 2,
        matchedCount: 2,
        totalDecisionCount: 5,
        importedDnfCount: 3,
        importedDnfError: true,
      }),
    ).toBe("Showing 2 of 5 past decisions.");

    // Filtered zero-match when neither local nor imported DNF books match
    expect(
      formatRecommendationStatus({
        ...base,
        hasActiveFilter: true,
        importedDnfCount: 0,
      }),
    ).toBe("No books match these filters.");

    // Other History filters ignore imported DNF fields
    expect(
      formatRecommendationStatus({
        ...base,
        decisionFilter: "rejected",
        importedDnfCount: 4,
      }),
    ).toBe("No passed books.");
  });
});
