<script lang="ts">
  import { tick, untrack } from "svelte";
  import { enhance, type SubmitFunction } from "$app/forms";
  import {
    BookOpen,
    Bookmark,
    Calendar,
    EyeOff,
    Filter,
    Library,
    Pencil,
    RefreshCw,
    RotateCcw,
    ThumbsDown,
    UserCheck,
    UserPlus,
    X,
  } from "@lucide/svelte";
  import type { FocusTarget } from "#lib/actions/modal-focus.js";
  import InlineAlert from "#lib/components/InlineAlert.svelte";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import ProfileField from "#lib/components/ProfileField.svelte";
  import StarRatingBadge from "#lib/components/StarRatingBadge.svelte";
  import {
    MAX_ENTITY_NOTE_LENGTH,
    parseEntityNote,
  } from "#lib/reading-history-quotes.js";
  import {
    buildFollowedAuthorKeySet,
    buildMutedAuthorKeySet,
    findMatchedFollowedAuthor,
    getMuteRuleMode,
    isAuthorFollowed,
    isAuthorMuted,
    type FollowedAuthor,
    type MutedAuthor,
  } from "#lib/muted-authors.js";
  import type {
    AuthorBacklistLocalStatus,
    AuthorBacklistResponse,
    AuthorBacklistWorkItem,
  } from "../../../routes/api/authors/backlist/+server.js";
  import type { AuthorBacklistShortlistResponse } from "../../../routes/api/authors/backlist/shortlist/+server.js";
  import type {
    AuthorSummaryCandidateItem,
    AuthorSummaryResponse,
    ProfileRole,
  } from "../../../routes/api/authors/summary/+server.js";
  import type {
    OptimisticChange,
    OptimisticContext,
    OptimisticFactory,
    SetPendingFn,
  } from "./types.js";

  let {
    open = false,
    role = "author",
    author = "",
    authorKey = null,
    opener = undefined,
    fallback = undefined,
    profileId = undefined,
    activeView = "discover",
    profileHeaders = {},
    followedAuthors = undefined,
    mutedAuthors = undefined,
    setPending = undefined,
    isPending = undefined,
    announceActionError = undefined,
    optimisticFollowAuthor = undefined,
    optimisticUnfollowAuthor = undefined,
    optimisticMuteAuthor = undefined,
    optimisticUnmuteAuthor = undefined,
    optimisticDecision = undefined,
    onFilterCurrentTab = undefined,
    onFilterInView = undefined,
    onShortlistWorkAdded = undefined,
    onShortlistWorkUndone = undefined,
    externalUndoEvent = null,
    onClose,
  }: {
    open?: boolean;
    role?: ProfileRole;
    author?: string;
    authorKey?: string | null;
    opener?: Element | null;
    fallback?: FocusTarget | readonly FocusTarget[];
    profileId?: string | null;
    activeView?: string;
    profileHeaders?: Record<string, string>;
    followedAuthors?: readonly FollowedAuthor[];
    mutedAuthors?: readonly MutedAuthor[];
    setPending?: SetPendingFn;
    isPending?: (key: string) => boolean;
    announceActionError?: (message: string) => void;
    optimisticFollowAuthor?: (authorName: string) => OptimisticFactory;
    optimisticUnfollowAuthor?: (key: string) => OptimisticFactory;
    optimisticMuteAuthor?: (authorName: string) => OptimisticFactory;
    optimisticUnmuteAuthor?: (key: string) => OptimisticFactory;
    optimisticDecision?: OptimisticFactory;
    onFilterCurrentTab?: (authorName: string) => void;
    onFilterInView?: (
      target: "discover" | "saved" | "decisions" | "history",
      authorName: string,
    ) => void;
    onShortlistWorkAdded?: (
      candidate: AuthorSummaryCandidateItem,
      alreadyShortlisted: boolean,
      meta?: {
        decision_id?: number;
        previous_status?: string;
        work_id: string;
      },
    ) => void;
    onShortlistWorkUndone?: (result: {
      candidateId: number;
      decisionId: number;
      workId: string;
      restoredStatus: string;
      deltaBook?: Record<string, unknown>;
    }) => void;
    externalUndoEvent?: {
      seq: number;
      items: ReadonlyArray<{ id: number; status: string }>;
    } | null;
    onClose: () => void;
  } = $props();

  const noopSubmit: SubmitFunction = () => async ({ update }) => {
    await update({ reset: false });
  };

  let loading = $state(false);
  let error = $state("");
  let actionError = $state("");
  let summary = $state<AuthorSummaryResponse | null>(null);
  let authorNoteEditing = $state(false);
  let authorNoteDraft = $state("");
  let authorNoteSaving = $state(false);
  let authorNoteError = $state("");
  let retrySeq = $state(0);
  let backlistLoading = $state(false);
  let backlistLoadingMore = $state(false);
  let backlistError = $state("");
  let backlistLoadMoreError = $state("");
  let backlistShortlistError = $state("");
  let backlistStatus = $state<"idle" | "ok" | "not_found">("idle");
  let backlistWorks = $state<AuthorBacklistWorkItem[]>([]);
  let backlistTotalWorks = $state(0);
  let backlistHasMore = $state(false);
  let backlistNextOffset = $state<number | null>(null);
  let backlistRetrySeq = $state(0);
  type RecentlyShortlistedWork = {
    workId: string;
    candidateId: number;
    decisionId: number;
    previousStatus: string;
    previousLocalStatus: AuthorBacklistLocalStatus;
    previousLocalCandidateId: number | null;
    previousCandidate: AuthorSummaryCandidateItem | null;
  };

  let backlistShortlistPending = $state<Record<string, boolean>>({});
  let backlistUndoPending = $state<Record<string, boolean>>({});
  let recentlyShortlistedWorks = $state<Record<string, RecentlyShortlistedWork>>({});
  let lastProcessedExternalUndoSeq = 0;
  let backlistLoadMoreController: AbortController | null = null;
  let modalInstanceOpen = false;
  let modalSessionEpoch = 0;
  let modalContentEl = $state<HTMLDivElement | null>(null);
  let closeButton = $state<HTMLButtonElement | null>(null);

  type AuthorActionBucket = "shortlist" | "discover" | "past_decisions";

  function findCandidateBucket(
    current: AuthorSummaryResponse,
    candidateId: number,
  ): { bucket: AuthorActionBucket; index: number } | null {
    const shortlistIndex = current.shortlist.findIndex(
      (item) => item.id === candidateId,
    );
    if (shortlistIndex !== -1) {
      return { bucket: "shortlist", index: shortlistIndex };
    }
    const discoverIndex = current.discover.findIndex(
      (item) => item.id === candidateId,
    );
    if (discoverIndex !== -1) {
      return { bucket: "discover", index: discoverIndex };
    }
    const pastIndex = current.past_decisions.findIndex(
      (item) => item.id === candidateId,
    );
    if (pastIndex !== -1) {
      return { bucket: "past_decisions", index: pastIndex };
    }
    return null;
  }

  async function restoreFocusAfterBucketChange(
    bucket: AuthorActionBucket | null,
    preferredIndex: number,
    expectedEpoch: number,
  ) {
    await tick();
    if (
      !open ||
      expectedEpoch !== modalSessionEpoch ||
      typeof document === "undefined"
    ) {
      return;
    }
    const active = document.activeElement;
    const dialogEl = modalContentEl?.closest("dialog");
    const activeIsDisabled =
      active instanceof HTMLElement && active.matches(":disabled");
    const focusInsideDialog = Boolean(
      active &&
        !activeIsDisabled &&
        (dialogEl
          ? dialogEl.contains(active) && active !== dialogEl
          : modalContentEl?.contains(active)),
    );
    if (focusInsideDialog) return;

    if (bucket && summary && modalContentEl) {
      const remaining = summary[bucket];
      const nextBook =
        remaining[preferredIndex] ?? remaining[preferredIndex - 1] ?? null;
      if (nextBook) {
        const bucketEl = modalContentEl.querySelector<HTMLElement>(
          `[data-author-bucket="${bucket}"]`,
        );
        const rowEl = bucketEl?.querySelector<HTMLElement>(
          `[data-author-book-id="${nextBook.id}"]`,
        );
        const nextButton = rowEl?.querySelector<HTMLButtonElement>(
          "button:not(:disabled)",
        );
        if (nextButton) {
          nextButton.focus({ preventScroll: true });
          return;
        }
      }
    }
    closeButton?.focus({ preventScroll: true });
  }

  // Narrators and translators share this view; only authors can be followed or muted.
  const isAuthor = $derived(role === "author");
  const noun = $derived(role[0].toUpperCase() + role.slice(1));
  const loadError = $derived(
    isAuthor
      ? "Author backlist could not be loaded."
      : "Contributor profile could not be loaded.",
  );

  const resolvedName = $derived(
    summary?.display_name?.trim() ||
      author.trim() ||
      authorKey?.trim() ||
      noun,
  );
  const resolvedKey = $derived(
    summary?.canonical_key?.trim() || authorKey?.trim().toLowerCase() || "",
  );

  const followedAuthorKeySet = $derived(
    buildFollowedAuthorKeySet(followedAuthors ?? []),
  );
  const mutedAuthorKeySet = $derived(
    buildMutedAuthorKeySet(mutedAuthors ?? []),
  );
  const matchedFollowed = $derived(
    followedAuthors
      ? (followedAuthors.find((entry) => resolvedKey && entry.key === resolvedKey) ??
          findMatchedFollowedAuthor(resolvedName, followedAuthors))
      : undefined,
  );
  const hideMutedAuthors = $derived(
    mutedAuthors
      ? mutedAuthors.filter((entry) => getMuteRuleMode(entry) === "hide")
      : undefined,
  );
  const matchedMuted = $derived(
    hideMutedAuthors
      ? (hideMutedAuthors.find((entry) => resolvedKey && entry.key === resolvedKey) ??
          findMatchedFollowedAuthor(resolvedName, hideMutedAuthors))
      : undefined,
  );

  const isFollowed = $derived(
    followedAuthors !== undefined
      ? Boolean(
          matchedFollowed ||
            (resolvedKey && followedAuthorKeySet.has(resolvedKey)) ||
            isAuthorFollowed(resolvedName, followedAuthorKeySet),
        )
      : Boolean(summary?.followed),
  );
  const isMuted = $derived(
    mutedAuthors !== undefined
      ? Boolean(
          matchedMuted ||
            (resolvedKey && mutedAuthorKeySet.has(resolvedKey)) ||
            isAuthorMuted(resolvedName, mutedAuthorKeySet),
        )
      : Boolean(summary?.muted),
  );

  const followPendingKey = $derived(
    `${isFollowed ? "unfollow" : "follow"}-modal-author-${resolvedKey || resolvedName}`,
  );
  const mutePendingKey = $derived(
    `${isMuted ? "unmute" : "mute"}-modal-author-${resolvedKey || resolvedName}`,
  );
  const followPending = $derived(isPending?.(followPendingKey) ?? false);
  const mutePending = $derived(isPending?.(mutePendingKey) ?? false);

  const totalBookCount = $derived(
    summary
      ? summary.read.length +
          summary.shortlist.length +
          summary.discover.length +
          summary.past_decisions.length
      : 0,
  );

  function effectiveBacklistStatus(
    work: AuthorBacklistWorkItem,
  ): AuthorBacklistLocalStatus {
    if (summary && work.local_candidate_id !== null) {
      if (summary.shortlist.some((item) => item.id === work.local_candidate_id)) {
        return "shortlist";
      }
      if (summary.discover.some((item) => item.id === work.local_candidate_id)) {
        return "discover";
      }
      if (
        summary.past_decisions.some((item) => item.id === work.local_candidate_id)
      ) {
        return "past_decisions";
      }
    }
    return work.local_status;
  }

  function formatBacklistLocalStatus(status: AuthorBacklistLocalStatus): string {
    if (status === "read") return "In Reading History";
    if (status === "shortlist") return "In Shortlist";
    if (status === "discover") return "In Discover";
    if (status === "past_decisions") return "Past Decision";
    return "Unread";
  }

  const unreadBacklistCount = $derived(
    backlistWorks.filter((work) => effectiveBacklistStatus(work) === "unread")
      .length,
  );

  $effect(() => {
    const isOpen = open;
    void role;
    const trimmedAuthor = author.trim();
    const trimmedKey = authorKey?.trim() ?? "";
    void trimmedAuthor;
    void trimmedKey;
    // A dialog reopened mid-fade keeps this instance; never show the last person.
    summary = null;
    modalSessionEpoch += 1;
    modalInstanceOpen = isOpen;
    actionError = "";
    authorNoteEditing = false;
    authorNoteDraft = "";
    authorNoteSaving = false;
    authorNoteError = "";
    backlistLoadMoreController?.abort();
    backlistLoadMoreController = null;
    backlistLoading = false;
    backlistLoadingMore = false;
    backlistError = "";
    backlistLoadMoreError = "";
    backlistShortlistError = "";
    backlistStatus = "idle";
    backlistWorks = [];
    backlistTotalWorks = 0;
    backlistHasMore = false;
    backlistNextOffset = null;
    backlistShortlistPending = {};
    backlistUndoPending = {};
    recentlyShortlistedWorks = {};
    lastProcessedExternalUndoSeq = untrack(() => externalUndoEvent?.seq ?? 0);
    return () => {
      modalInstanceOpen = false;
      backlistLoadMoreController?.abort();
      backlistLoadMoreController = null;
    };
  });

  function mapRestoredStatusToLocalStatus(
    restoredStatus: string,
  ): AuthorBacklistLocalStatus {
    if (restoredStatus === "saved" || restoredStatus === "imported") {
      return "shortlist";
    }
    if (restoredStatus === "recommended") {
      return "discover";
    }
    if (
      restoredStatus === "maybe_later" ||
      restoredStatus === "dnf" ||
      restoredStatus === "rejected"
    ) {
      return "past_decisions";
    }
    if (restoredStatus === "read") {
      return "read";
    }
    return "unread";
  }

  function applyLocalBacklistUndo(
    recent: RecentlyShortlistedWork,
    restoredStatus: string,
  ) {
    // A recommended candidate excluded by source filters was never visible in Discover.
    const hiddenFromDiscover =
      restoredStatus === "recommended" &&
      recent.previousLocalStatus === "unread" &&
      !recent.previousCandidate;
    const nextLocalStatus = hiddenFromDiscover
      ? "unread"
      : mapRestoredStatusToLocalStatus(restoredStatus);
    const nextLocalCandidateId =
      nextLocalStatus === "unread" ? null : recent.candidateId;
    backlistWorks = backlistWorks.map((item) =>
      item.work_id === recent.workId
        ? {
            ...item,
            local_status: nextLocalStatus,
            local_candidate_id: nextLocalCandidateId,
          }
        : item,
    );
    if (summary) {
      const existingShortlistItem = summary.shortlist.find(
        (item) => item.id === recent.candidateId,
      );
      const nextShortlist = summary.shortlist.filter(
        (item) => item.id !== recent.candidateId,
      );
      const restoredCandidate: AuthorSummaryCandidateItem | null =
        recent.previousCandidate
          ? { ...recent.previousCandidate, status: restoredStatus }
          : existingShortlistItem
            ? { ...existingShortlistItem, status: restoredStatus }
            : null;
      const nextDiscover =
        nextLocalStatus === "discover" && restoredCandidate
          ? [
              restoredCandidate,
              ...summary.discover.filter(
                (item) => item.id !== recent.candidateId,
              ),
            ]
          : summary.discover.filter((item) => item.id !== recent.candidateId);
      const nextPast =
        nextLocalStatus === "past_decisions" && restoredCandidate
          ? [
              restoredCandidate,
              ...summary.past_decisions.filter(
                (item) => item.id !== recent.candidateId,
              ),
            ]
          : summary.past_decisions.filter(
              (item) => item.id !== recent.candidateId,
            );
      const upcomingCount = [...nextShortlist, ...nextDiscover].filter(
        (item) => item.release_status === "upcoming",
      ).length;
      summary = {
        ...summary,
        upcoming_count: upcomingCount,
        counts: {
          read: summary.read.length,
          shortlist: nextShortlist.length,
          discover: nextDiscover.length,
          past_decisions: nextPast.length,
        },
        shortlist: nextShortlist,
        discover: nextDiscover,
        past_decisions: nextPast,
      };
    }
    if (recent.workId in recentlyShortlistedWorks) {
      const nextRecent = { ...recentlyShortlistedWorks };
      delete nextRecent[recent.workId];
      recentlyShortlistedWorks = nextRecent;
    }
  }

  $effect(() => {
    const evt = externalUndoEvent;
    if (!evt || evt.seq <= lastProcessedExternalUndoSeq) return;
    lastProcessedExternalUndoSeq = evt.seq;
    if (!open || !modalInstanceOpen) return;
    for (const item of evt.items) {
      const matchedEntry = Object.values(recentlyShortlistedWorks).find(
        (entry) => entry.candidateId === item.id,
      );
      if (matchedEntry) {
        applyLocalBacklistUndo(matchedEntry, item.status);
        continue;
      }
      const matchedWork = backlistWorks.find(
        (work) => work.local_candidate_id === item.id,
      );
      if (matchedWork) {
        applyLocalBacklistUndo(
          {
            workId: matchedWork.work_id,
            candidateId: item.id,
            decisionId: 0,
            previousStatus: item.status,
            previousLocalStatus: mapRestoredStatusToLocalStatus(item.status),
            previousLocalCandidateId: item.status === "new" ? null : item.id,
            previousCandidate: null,
          },
          item.status,
        );
      }
    }
  });

  $effect(() => {
    const trimmedAuthor = author.trim();
    const trimmedKey = authorKey?.trim() ?? "";
    const currentRetry = retrySeq;
    const headers = profileHeaders;
    void currentRetry;

    if (!open || (!trimmedAuthor && !trimmedKey)) {
      loading = false;
      error = "";
      return;
    }

    const controller = new AbortController();
    loading = true;
    error = "";

    const params = new URLSearchParams();
    if (trimmedAuthor) params.set("author", trimmedAuthor);
    if (trimmedKey) params.set("key", trimmedKey);
    if (role !== "author") params.set("role", role);
    const fallbackError = loadError;

    void fetch(`/api/authors/summary?${params.toString()}`, {
      headers,
      signal: controller.signal,
    })
      .then(async (response) => {
        const payload = await response.json().catch(() => null);
        if (!response.ok) {
          const message =
            payload && typeof payload.message === "string" && payload.message.trim()
              ? payload.message
              : fallbackError;
          throw new Error(message);
        }
        summary = payload as AuthorSummaryResponse;
        loading = false;
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        error =
          err instanceof Error && err.message.trim()
            ? err.message
            : fallbackError;
        loading = false;
      });

    return () => {
      controller.abort();
    };
  });

  function retryLoad() {
    retrySeq += 1;
  }

  $effect(() => {
    const trimmedAuthor = author.trim();
    const trimmedKey = authorKey?.trim() ?? "";
    const currentRetry = backlistRetrySeq;
    const headers = profileHeaders;
    void currentRetry;

    if (!open || !isAuthor || (!trimmedAuthor && !trimmedKey)) {
      backlistLoading = false;
      backlistError = "";
      return;
    }

    const controller = new AbortController();
    const requestEpoch = modalSessionEpoch;
    backlistLoading = true;
    backlistError = "";
    backlistLoadMoreError = "";
    backlistShortlistError = "";

    const params = new URLSearchParams();
    if (trimmedAuthor) params.set("author", trimmedAuthor);
    if (trimmedKey) params.set("key", trimmedKey);
    params.set("offset", "0");
    params.set("limit", "20");

    void fetch(`/api/authors/backlist?${params.toString()}`, {
      headers,
      signal: controller.signal,
    })
      .then(async (response) => {
        const payload = (await response.json().catch(() => null)) as
          | (AuthorBacklistResponse & { message?: string })
          | null;
        if (!response.ok) {
          const message =
            payload && typeof payload.message === "string" && payload.message.trim()
              ? payload.message
              : "Open Library backlist could not be loaded.";
          throw new Error(message);
        }
        if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
        const data = payload as AuthorBacklistResponse;
        backlistStatus = data.status === "not_found" ? "not_found" : "ok";
        backlistWorks = Array.isArray(data.works) ? data.works : [];
        backlistTotalWorks = typeof data.total_works === "number" ? data.total_works : 0;
        backlistHasMore = Boolean(data.has_more);
        backlistNextOffset =
          typeof data.next_offset === "number" ? data.next_offset : null;
        backlistLoading = false;
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
        backlistError =
          err instanceof Error && err.message.trim()
            ? err.message
            : "Open Library backlist could not be loaded.";
        backlistLoading = false;
      });

    return () => {
      controller.abort();
    };
  });

  function retryBacklistLoad() {
    backlistRetrySeq += 1;
  }

  async function loadMoreBacklist() {
    if (
      !isAuthor ||
      backlistLoadingMore ||
      !backlistHasMore ||
      backlistNextOffset === null
    ) {
      return;
    }
    const trimmedAuthor = author.trim();
    const trimmedKey = authorKey?.trim() ?? "";
    if (!trimmedAuthor && !trimmedKey) return;

    backlistLoadMoreController?.abort();
    const controller = new AbortController();
    backlistLoadMoreController = controller;
    const requestEpoch = modalSessionEpoch;
    backlistLoadingMore = true;
    backlistLoadMoreError = "";

    const params = new URLSearchParams();
    if (trimmedAuthor) params.set("author", trimmedAuthor);
    if (trimmedKey) params.set("key", trimmedKey);
    params.set("offset", String(backlistNextOffset));
    params.set("limit", "20");

    try {
      const response = await fetch(`/api/authors/backlist?${params.toString()}`, {
        headers: profileHeaders,
        signal: controller.signal,
      });
      const payload = (await response.json().catch(() => null)) as
        | (AuthorBacklistResponse & { message?: string })
        | null;
      if (!response.ok) {
        const message =
          payload && typeof payload.message === "string" && payload.message.trim()
            ? payload.message
            : "More Open Library works could not be loaded.";
        throw new Error(message);
      }
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
      const data = payload as AuthorBacklistResponse;
      const incoming = Array.isArray(data.works) ? data.works : [];
      const seen = new Set(backlistWorks.map((item) => item.work_id));
      const merged = [...backlistWorks];
      for (const item of incoming) {
        if (!seen.has(item.work_id)) {
          seen.add(item.work_id);
          merged.push(item);
        }
      }
      backlistWorks = merged;
      backlistTotalWorks =
        typeof data.total_works === "number" ? data.total_works : backlistTotalWorks;
      backlistHasMore = Boolean(data.has_more);
      backlistNextOffset =
        typeof data.next_offset === "number" ? data.next_offset : null;
      backlistLoadingMore = false;
    } catch (err: unknown) {
      if (controller.signal.aborted) return;
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
      backlistLoadMoreError =
        err instanceof Error && err.message.trim()
          ? err.message
          : "More Open Library works could not be loaded.";
      backlistLoadingMore = false;
    }
  }

  async function shortlistBacklistWork(work: AuthorBacklistWorkItem) {
    if (backlistShortlistPending[work.work_id]) return;
    const requestEpoch = modalSessionEpoch;
    backlistShortlistPending = {
      ...backlistShortlistPending,
      [work.work_id]: true,
    };
    backlistShortlistError = "";

    try {
      const response = await fetch("/api/authors/backlist/shortlist", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          title: work.title,
          author: work.author || resolvedName,
          work_id: work.work_id,
          first_publication_year: work.first_publication_year,
        }),
      });
      const payload = (await response.json().catch(() => null)) as
        | (AuthorBacklistShortlistResponse & { message?: string; detail?: string })
        | null;
      if (!response.ok || !payload?.candidate) {
        const message =
          (payload && typeof payload.message === "string" && payload.message.trim()) ||
          (payload && typeof payload.detail === "string" && payload.detail.trim()) ||
          "Book could not be added to your Shortlist.";
        throw new Error(message);
      }
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
      const savedCandidate = payload.candidate;
      const previousCandidate =
        summary?.discover.find((item) => item.id === savedCandidate.id) ??
        summary?.past_decisions.find((item) => item.id === savedCandidate.id) ??
        null;
      const previousLocalStatus = work.local_status;
      const previousLocalCandidateId = work.local_candidate_id;
      backlistWorks = backlistWorks.map((item) =>
        item.work_id === work.work_id
          ? {
              ...item,
              local_status: "shortlist",
              local_candidate_id: savedCandidate.id,
            }
          : item,
      );
      if (summary) {
        const nextShortlist = [
          savedCandidate,
          ...summary.shortlist.filter((item) => item.id !== savedCandidate.id),
        ];
        const nextDiscover = summary.discover.filter(
          (item) => item.id !== savedCandidate.id,
        );
        const nextPast = summary.past_decisions.filter(
          (item) => item.id !== savedCandidate.id,
        );
        const upcomingCount = [...nextShortlist, ...nextDiscover].filter(
          (item) => item.release_status === "upcoming",
        ).length;
        summary = {
          ...summary,
          upcoming_count: upcomingCount,
          counts: {
            read: summary.read.length,
            shortlist: nextShortlist.length,
            discover: nextDiscover.length,
            past_decisions: nextPast.length,
          },
          shortlist: nextShortlist,
          discover: nextDiscover,
          past_decisions: nextPast,
        };
      }
      const alreadyShortlisted = Boolean(payload.already_shortlisted);
      const decisionId =
        typeof payload.decision_id === "number" &&
        Number.isInteger(payload.decision_id) &&
        payload.decision_id > 0
          ? payload.decision_id
          : undefined;
      const previousStatus =
        typeof payload.previous_status === "string" && payload.previous_status.trim()
          ? payload.previous_status.trim()
          : undefined;
      if (!alreadyShortlisted && decisionId !== undefined) {
        recentlyShortlistedWorks = {
          ...recentlyShortlistedWorks,
          [work.work_id]: {
            workId: work.work_id,
            candidateId: savedCandidate.id,
            decisionId,
            previousStatus: previousStatus ?? "new",
            previousLocalStatus,
            previousLocalCandidateId,
            previousCandidate,
          },
        };
      }
      onShortlistWorkAdded?.(savedCandidate, alreadyShortlisted, {
        ...(decisionId !== undefined ? { decision_id: decisionId } : {}),
        ...(previousStatus !== undefined ? { previous_status: previousStatus } : {}),
        work_id: payload.work_id || work.work_id,
      });
    } catch (err: unknown) {
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
      const message =
        err instanceof Error && err.message.trim()
          ? err.message
          : "Book could not be added to your Shortlist.";
      backlistShortlistError = message;
      announceActionError?.(message);
    } finally {
      if (modalInstanceOpen && requestEpoch === modalSessionEpoch) {
        const nextPending = { ...backlistShortlistPending };
        delete nextPending[work.work_id];
        backlistShortlistPending = nextPending;
      }
    }
  }

  async function undoBacklistShortlist(
    work: AuthorBacklistWorkItem,
    recent: RecentlyShortlistedWork,
  ) {
    if (backlistUndoPending[work.work_id]) return;
    const requestEpoch = modalSessionEpoch;
    backlistUndoPending = {
      ...backlistUndoPending,
      [work.work_id]: true,
    };
    backlistShortlistError = "";

    try {
      const response = await fetch("/api/recommendations/bulk-undo", {
        method: "POST",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          decisions: [{ id: recent.candidateId, decision_id: recent.decisionId }],
        }),
      });
      const payload = (await response.json().catch(() => null)) as {
        items?: Array<Record<string, unknown>>;
        message?: string;
        detail?: string;
      } | null;
      if (!response.ok) {
        const message =
          (payload && typeof payload.message === "string" && payload.message.trim()) ||
          (payload && typeof payload.detail === "string" && payload.detail.trim()) ||
          "Shortlist action could not be undone.";
        throw new Error(message);
      }
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
      const firstItem = Array.isArray(payload?.items)
        ? payload.items.find(
            (entry) =>
              entry &&
              typeof entry === "object" &&
              Number(entry.id) === recent.candidateId,
          ) ?? payload.items[0]
        : undefined;
      const restoredStatus =
        firstItem && typeof firstItem.status === "string" && firstItem.status.trim()
          ? firstItem.status.trim()
          : recent.previousStatus;
      applyLocalBacklistUndo(recent, restoredStatus);
      onShortlistWorkUndone?.({
        candidateId: recent.candidateId,
        decisionId: recent.decisionId,
        workId: work.work_id,
        restoredStatus,
        ...(firstItem ? { deltaBook: firstItem } : {}),
      });
      await tick();
      if (
        open &&
        requestEpoch === modalSessionEpoch &&
        typeof document !== "undefined"
      ) {
        const active = document.activeElement;
        const dialogEl = modalContentEl?.closest("dialog");
        const focusInsideDialog = Boolean(
          active &&
            (dialogEl
              ? dialogEl.contains(active) && active !== dialogEl
              : modalContentEl?.contains(active)),
        );
        if (!focusInsideDialog) {
          const shortlistBtn = modalContentEl?.querySelector<HTMLElement>(
            `[data-author-backlist-shortlist="${CSS.escape(work.work_id)}"]`,
          );
          (shortlistBtn ?? closeButton)?.focus({ preventScroll: true });
        }
      }
    } catch (err: unknown) {
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
      const message =
        err instanceof Error && err.message.trim()
          ? err.message
          : "Shortlist action could not be undone.";
      backlistShortlistError = message;
      announceActionError?.(message);
    } finally {
      if (modalInstanceOpen && requestEpoch === modalSessionEpoch) {
        const nextPending = { ...backlistUndoPending };
        delete nextPending[work.work_id];
        backlistUndoPending = nextPending;
      }
    }
  }

  async function openAuthorNoteEditor() {
    if (authorNoteSaving) return;
    authorNoteDraft = summary?.note ?? "";
    authorNoteError = "";
    authorNoteEditing = true;
    await tick();
    if (typeof document !== "undefined") {
      document.getElementById("author-modal-note-input")?.focus();
    }
  }

  async function cancelAuthorNoteEditor() {
    if (authorNoteSaving) return;
    authorNoteEditing = false;
    authorNoteError = "";
    await tick();
    if (typeof document !== "undefined") {
      modalContentEl
        ?.querySelector<HTMLElement>("[data-author-modal-note-edit]")
        ?.focus({ preventScroll: true });
    }
  }

  async function saveAuthorNote(nextRawNote?: string) {
    if (authorNoteSaving || !summary) return;
    const rawValue = nextRawNote !== undefined ? nextRawNote : authorNoteDraft;
    const parsed = parseEntityNote(rawValue);
    if (!parsed.ok) {
      authorNoteError = parsed.message;
      await tick();
      document.getElementById("author-modal-note-input")?.focus();
      return;
    }

    const requestEpoch = modalSessionEpoch;
    const entityKey = resolvedKey || resolvedName;
    authorNoteSaving = true;
    authorNoteError = "";

    try {
      const response = await fetch("/api/entity-notes", {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...profileHeaders,
        },
        body: JSON.stringify({
          entity_type: role,
          entity_key: entityKey,
          display_name: resolvedName,
          note: parsed.value,
        }),
      });
      const payload = (await response.json().catch(() => null)) as {
        note?: string;
        updated_at?: string | null;
        message?: string;
        detail?: string;
      } | null;
      if (!response.ok) {
        const message =
          (payload && typeof payload.message === "string" && payload.message.trim()) ||
          (payload && typeof payload.detail === "string" && payload.detail.trim()) ||
          `${noun} note could not be saved.`;
        throw new Error(message);
      }
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
      const savedNote = typeof payload?.note === "string" ? payload.note : parsed.value;
      const savedUpdatedAt =
        typeof payload?.updated_at === "string" ? payload.updated_at : null;
      summary = {
        ...summary,
        note: savedNote,
        note_updated_at: savedUpdatedAt,
      };
      authorNoteDraft = savedNote;
      authorNoteEditing = false;
      authorNoteSaving = false;
      await tick();
      modalContentEl
        ?.querySelector<HTMLElement>("[data-author-modal-note-edit]")
        ?.focus({ preventScroll: true });
    } catch (err: unknown) {
      if (!modalInstanceOpen || requestEpoch !== modalSessionEpoch) return;
      const message =
        err instanceof Error && err.message.trim()
          ? err.message
          : `${noun} note could not be saved.`;
      authorNoteError = message;
      announceActionError?.(message);
      authorNoteSaving = false;
    }
  }

  function formatPastDecisionStatus(status: string): string {
    if (status === "maybe_later") return "Snoozed";
    if (status === "dnf") return "Did not finish";
    if (status === "rejected") return "Passed";
    return status;
  }

  function formatReleaseDate(item: AuthorSummaryCandidateItem): string | null {
    if (item.release_date && item.date_kind !== "source") {
      return item.release_date;
    }
    if (item.first_publication_year) {
      return String(item.first_publication_year);
    }
    return null;
  }

  function moveCandidateInSummary(
    current: AuthorSummaryResponse,
    candidateId: number,
    nextStatus: string,
  ): AuthorSummaryResponse {
    const allCandidates = [
      ...current.shortlist,
      ...current.discover,
      ...current.past_decisions,
    ];
    const target = allCandidates.find((item) => item.id === candidateId);
    if (!target) return current;

    const updatedItem: AuthorSummaryCandidateItem = {
      ...target,
      status: nextStatus,
    };
    const nextShortlist = current.shortlist.filter((item) => item.id !== candidateId);
    const nextDiscover = current.discover.filter((item) => item.id !== candidateId);
    const nextPast = current.past_decisions.filter((item) => item.id !== candidateId);

    if (nextStatus === "saved" || nextStatus === "imported") {
      nextShortlist.unshift(updatedItem);
    } else if (nextStatus === "recommended") {
      nextDiscover.unshift(updatedItem);
    } else if (
      nextStatus === "rejected" ||
      nextStatus === "maybe_later" ||
      nextStatus === "dnf"
    ) {
      nextPast.unshift(updatedItem);
    }

    const upcomingCount = [...nextShortlist, ...nextDiscover].filter(
      (item) => item.release_status === "upcoming",
    ).length;

    return {
      ...current,
      upcoming_count: upcomingCount,
      counts: {
        read: current.read.length,
        shortlist: nextShortlist.length,
        discover: nextDiscover.length,
        past_decisions: nextPast.length,
      },
      shortlist: nextShortlist,
      discover: nextDiscover,
      past_decisions: nextPast,
    };
  }

  function optimisticModalDecision(
    formData: FormData,
    context?: OptimisticContext,
  ): OptimisticChange {
    const parentChange = optimisticDecision?.(formData, context);
    const id = Number(formData.get("id"));
    const status = String(formData.get("status") ?? "");
    const previousSummary = summary;
    const epoch = modalSessionEpoch;
    const sourceLocation =
      summary && Number.isInteger(id) && status
        ? findCandidateBucket(summary, id)
        : null;
    if (summary && Number.isInteger(id) && status) {
      summary = moveCandidateInSummary(summary, id, status);
      if (sourceLocation) {
        void restoreFocusAfterBucketChange(
          sourceLocation.bucket,
          sourceLocation.index,
          epoch,
        );
      }
    }
    return {
      beforeUpdate() {
        parentChange?.beforeUpdate?.();
      },
      commit(result) {
        parentChange?.commit?.(result);
      },
      rollback() {
        if (previousSummary && modalInstanceOpen && modalSessionEpoch === epoch) {
          summary = previousSummary;
          if (sourceLocation) {
            void restoreFocusAfterBucketChange(
              sourceLocation.bucket,
              sourceLocation.index,
              epoch,
            );
          }
        }
        parentChange?.rollback?.();
      },
    };
  }

  function enhanceModalAction(
    actionKey: string,
    resolveOptimistic?: () => OptimisticFactory | undefined,
    options?: {
      previousBookStatuses?: ReadonlyMap<number, string>;
    },
  ): SubmitFunction {
    if (!setPending) {
      return noopSubmit;
    }
    let submittedEpoch = modalSessionEpoch;
    return setPending(
      actionKey,
      (formData, context) => {
        submittedEpoch = modalSessionEpoch;
        actionError = "";
        return resolveOptimistic?.()?.(formData, context);
      },
      {
        ...options,
        onError: (message) => {
          const trimmed = message.trim();
          if (!trimmed) return;
          if (!modalInstanceOpen || modalSessionEpoch !== submittedEpoch) {
            announceActionError?.(trimmed);
            return;
          }
          actionError = trimmed;
        },
      },
    );
  }

  function enhanceDecision(
    actionKey: string,
    bookId?: number,
    previousStatus?: string,
  ): SubmitFunction {
    const previousBookStatuses =
      bookId !== undefined && previousStatus
        ? new Map<number, string>([[bookId, previousStatus]])
        : undefined;
    return enhanceModalAction(actionKey, () => optimisticModalDecision, {
      ...(previousBookStatuses ? { previousBookStatuses } : {}),
    });
  }

  function handleFilterCurrentTab() {
    if (!onFilterCurrentTab) return;
    onFilterCurrentTab(resolvedName);
    onClose();
  }

  function handleFilterBucket(
    target: "discover" | "saved" | "decisions" | "history",
  ) {
    if (!onFilterInView) return;
    onFilterInView(target, resolvedName);
    onClose();
  }
</script>

<ModalDialog
  {open}
  ariaLabelledby="author-backlist-modal-title"
  {opener}
  {fallback}
  {onClose}
  class="card w-[min(46rem,calc(100vw-1.5rem))] preset-filled-surface-100-900 p-5 shadow-2xl sm:p-6"
>
  <div
    bind:this={modalContentEl}
    data-author-backlist-modal={role}
    class="flex flex-col gap-4"
  >
    <div class="flex items-start justify-between gap-3">
      <div class="min-w-0">
        <p class="text-xs font-semibold uppercase tracking-[0.16em] text-surface-700-300">
          {isAuthor ? "Author backlist" : noun}
        </p>
        <h2
          id="author-backlist-modal-title"
          class="text-reflow mt-0.5 text-xl font-semibold text-surface-950-50 sm:text-2xl"
        >
          {resolvedName}
        </h2>
        {#if summary}
          <div class="mt-2 flex flex-wrap items-center gap-1.5 text-xs">
            <span class="badge badge-sm preset-tonal-success tabular-nums" data-author-summary-read-count>
              {summary.read_count} read
            </span>
            {#if summary.average_rating !== null}
              <span class="badge badge-sm preset-tonal-surface tabular-nums" data-author-summary-avg-rating>
                {summary.average_rating.toFixed(1)} ★ avg
              </span>
            {/if}
            {#if summary.upcoming_count > 0}
              <span class="badge badge-sm preset-tonal-secondary tabular-nums" data-author-summary-upcoming-count>
                {summary.upcoming_count} upcoming
              </span>
            {/if}
            {#if isFollowed}
              <span class="badge badge-sm preset-tonal-primary" data-author-modal-following-badge>
                Following
              </span>
            {/if}
            {#if isMuted}
              <span class="badge badge-sm preset-tonal-warning" data-author-modal-muted-badge>
                Muted
              </span>
            {/if}
          </div>
        {/if}
      </div>
      <button
        type="button"
        bind:this={closeButton}
        data-author-modal-close
        class="btn btn-icon btn-sm focus-ring min-h-10 min-w-10 shrink-0 preset-tonal-surface"
        aria-label={isAuthor ? "Close author backlist" : `Close ${role} profile`}
        onclick={onClose}
      >
        <X size={16} aria-hidden="true" />
      </button>
    </div>

    <div class="flex flex-wrap items-center gap-2 border-y border-surface-300-700/40 py-3">
      {#if isAuthor}
        <form
          method="POST"
          action={isFollowed ? "?/unfollowAuthor" : "?/followAuthor"}
          class="shrink-0"
          {@attach enhance(enhanceModalAction(followPendingKey, () =>
            isFollowed
              ? optimisticUnfollowAuthor?.(matchedFollowed?.key ?? resolvedKey)
              : optimisticFollowAuthor?.(resolvedName),
          ))}
        >
          <ProfileField {profileId} view={activeView} />
          {#if isFollowed}
            <input type="hidden" name="key" value={matchedFollowed?.key ?? resolvedKey} />
            <input type="hidden" name="name" value={matchedFollowed?.name ?? resolvedName} />
          {:else}
            <input type="hidden" name="author" value={resolvedName} />
          {/if}
          <button
            type="submit"
            data-author-modal-follow-toggle
            aria-pressed={isFollowed}
            aria-label={isFollowed ? `Unfollow ${resolvedName}` : `Follow ${resolvedName}`}
            aria-disabled={followPending || undefined}
            aria-busy={followPending}
            class={`btn btn-sm focus-ring min-h-10 px-3 text-xs ${isFollowed ? "preset-tonal-primary" : "preset-filled-primary-500"}`}
          >
            {#if followPending}
              <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
            {:else if isFollowed}
              <UserCheck size={14} aria-hidden="true" />
            {:else}
              <UserPlus size={14} aria-hidden="true" />
            {/if}
            <span>{isFollowed ? "Following" : "Follow"}</span>
          </button>
        </form>

        <form
          method="POST"
          action={isMuted ? "?/unmuteAuthor" : "?/muteAuthor"}
          class="shrink-0"
          {@attach enhance(enhanceModalAction(mutePendingKey, () =>
            isMuted
              ? optimisticUnmuteAuthor?.(matchedMuted?.key ?? resolvedKey)
              : optimisticMuteAuthor?.(resolvedName),
          ))}
        >
          <ProfileField {profileId} view={activeView} />
          {#if isMuted}
            <input type="hidden" name="key" value={matchedMuted?.key ?? resolvedKey} />
            <input type="hidden" name="name" value={matchedMuted?.name ?? resolvedName} />
          {:else}
            <input type="hidden" name="author" value={resolvedName} />
          {/if}
          <button
            type="submit"
            data-author-modal-mute-toggle
            aria-pressed={isMuted}
            aria-label={isMuted ? `Unmute ${resolvedName}` : `Mute ${resolvedName}`}
            aria-disabled={mutePending || undefined}
            aria-busy={mutePending}
            class={`btn btn-sm focus-ring min-h-10 px-3 text-xs ${isMuted ? "preset-tonal-warning" : "preset-tonal-surface"}`}
          >
            {#if mutePending}
              <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
            {:else}
              <EyeOff size={14} aria-hidden="true" />
            {/if}
            <span>{isMuted ? "Unmute author" : "Mute author"}</span>
          </button>
        </form>
      {/if}

      {#if onFilterCurrentTab}
        <button
          type="button"
          data-author-modal-filter-tab
          class="btn btn-sm focus-ring ml-auto min-h-10 px-3 text-xs preset-tonal-surface"
          onclick={handleFilterCurrentTab}
        >
          <Filter size={14} aria-hidden="true" />
          <span>Filter current tab</span>
        </button>
      {/if}
    </div>

    {#if actionError}
      <div data-author-modal-action-error>
        <InlineAlert message={actionError} size="sm" />
      </div>
    {/if}

    {#if loading}
      <div
        data-author-modal-loading
        aria-busy="true"
        class="flex min-h-40 items-center justify-center gap-3 rounded-lg preset-tonal-surface p-6 text-sm text-surface-700-300"
      >
        <RefreshCw size={16} class="animate-spin" aria-hidden="true" />
        <span>{isAuthor ? "Loading author backlist…" : `Loading ${role} profile…`}</span>
      </div>
    {:else if error}
      <div
        data-author-modal-error
        class="flex flex-col items-start gap-3 rounded-lg preset-tonal-surface p-4"
      >
        <InlineAlert message={error} />
        <button
          type="button"
          data-author-modal-retry
          class="btn btn-sm focus-ring min-h-10 preset-filled-primary-500"
          onclick={retryLoad}
        >
          <RefreshCw size={14} aria-hidden="true" />
          <span>Try again</span>
        </button>
      </div>
    {:else if summary}
      <div class="flex flex-col gap-5">
        <!-- Author personal note -->
        <section
          aria-labelledby="author-modal-note-heading"
          data-author-modal-note-section
          class="rounded-container bg-surface-500/10 p-3.5"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h3
              id="author-modal-note-heading"
              class="text-xs font-semibold text-surface-700-300"
            >
              {noun} note
            </h3>
            {#if !authorNoteEditing}
              <button
                type="button"
                data-author-modal-note-edit
                aria-label={summary.note?.trim() ? `Edit ${role} note for ${resolvedName}` : `Add ${role} note for ${resolvedName}`}
                class="btn btn-xs focus-ring min-h-8 px-2.5 text-xs preset-tonal-surface"
                onclick={() => void openAuthorNoteEditor()}
              >
                <Pencil size={12} aria-hidden="true" />
                <span>{summary.note?.trim() ? "Edit note" : "Add note"}</span>
              </button>
            {/if}
          </div>
          {#if authorNoteEditing}
            <form
              novalidate
              data-author-modal-note-form
              aria-label={`Personal note for ${resolvedName}`}
              class="mt-2.5 space-y-2"
              onsubmit={(event) => {
                event.preventDefault();
                void saveAuthorNote();
              }}
            >
              <label for="author-modal-note-input" class="sr-only">
                Personal note for {resolvedName}
              </label>
              <textarea
                id="author-modal-note-input"
                data-author-modal-note-input
                rows="3"
                maxlength={MAX_ENTITY_NOTE_LENGTH}
                placeholder={isAuthor
                  ? "Reading order, world-building reminders, or backlist priorities…"
                  : role === "narrator"
                    ? "Pacing, character voices, or audiobook impressions…"
                    : "Prose style, fidelity, or favorite translated editions…"}
                value={authorNoteDraft}
                readonly={authorNoteSaving}
                aria-busy={authorNoteSaving}
                oninput={(event) => {
                  if (authorNoteSaving) return;
                  authorNoteDraft = (event.currentTarget as HTMLTextAreaElement).value;
                  authorNoteError = "";
                }}
                onkeydown={(event) => {
                  if (event.key === "Escape" && !authorNoteSaving) {
                    event.preventDefault();
                    void cancelAuthorNoteEditor();
                  }
                }}
                class="textarea w-full rounded-lg px-2.5 py-1.5 text-xs preset-tonal-surface"
              ></textarea>
              {#if authorNoteError}
                <div data-author-modal-note-error>
                  <InlineAlert message={authorNoteError} size="sm" />
                </div>
              {/if}
              <div class="flex flex-wrap items-center gap-2">
                <button
                  type="submit"
                  data-author-modal-note-save
                  aria-disabled={authorNoteSaving || undefined}
                  aria-busy={authorNoteSaving}
                  class="btn btn-xs focus-ring min-h-8 px-3 text-xs preset-filled-primary-500"
                >
                  {#if authorNoteSaving}
                    <RefreshCw size={12} class="animate-spin" aria-hidden="true" />
                  {/if}
                  <span>Save note</span>
                </button>
                {#if summary.note?.trim()}
                  <button
                    type="button"
                    data-author-modal-note-clear
                    aria-disabled={authorNoteSaving || undefined}
                    aria-busy={authorNoteSaving}
                    class="btn btn-xs focus-ring min-h-8 px-2.5 text-xs preset-tonal-error"
                    onclick={() => void saveAuthorNote("")}
                  >
                    Clear note
                  </button>
                {/if}
                <button
                  type="button"
                  data-author-modal-note-cancel
                  aria-disabled={authorNoteSaving || undefined}
                  class="btn btn-xs focus-ring min-h-8 px-2.5 text-xs preset-tonal-surface"
                  onclick={() => void cancelAuthorNoteEditor()}
                >
                  Cancel
                </button>
              </div>
            </form>
          {:else if summary.note?.trim()}
            <p
              data-author-modal-note-text
              class="text-reflow mt-2 whitespace-pre-wrap text-xs leading-5 text-surface-900-100"
            >
              {summary.note}
            </p>
          {:else}
            <p
              data-author-modal-note-empty
              class="mt-1.5 text-xs text-surface-700-300"
            >
              No personal note yet.
            </p>
          {/if}
        </section>

        {#if totalBookCount === 0}
          <div
            data-author-modal-empty
            class="rounded-lg preset-tonal-surface p-6 text-center text-sm text-surface-700-300"
          >
            No books {isAuthor ? "by" : role === "narrator" ? "narrated by" : "translated by"} <strong class="font-semibold text-surface-950-50">{resolvedName}</strong> were found across your Reading History, Shortlist, Discover, or Past Decisions yet.
          </div>
        {:else}
        <!-- Reading History -->
        <section aria-labelledby="author-bucket-read-heading" data-author-bucket="read">
          <div class="mb-2 flex items-center justify-between gap-2">
            <h3
              id="author-bucket-read-heading"
              class="flex items-center gap-2 text-sm font-semibold text-surface-950-50"
            >
              <BookOpen size={15} aria-hidden="true" />
              <span>Reading History</span>
              <span class="badge badge-sm preset-tonal-success tabular-nums">{summary.read.length}</span>
            </h3>
            {#if onFilterInView && summary.read.length > 0}
              <button
                type="button"
                data-author-bucket-filter="history"
                class="btn btn-xs focus-ring min-h-8 px-2.5 text-xs preset-tonal-surface"
                onclick={() => handleFilterBucket("history")}
              >
                Filter History
              </button>
            {/if}
          </div>
          {#if summary.read.length > 0}
            <ul class="space-y-2">
              {#each summary.read as item (item.id)}
                <li class="flex flex-wrap items-start justify-between gap-2 rounded-container bg-surface-500/10 p-3">
                  <div class="min-w-0 flex-1">
                    <p class="text-reflow text-sm font-medium text-surface-950-50">{item.title}</p>
                    {#if !isAuthor}
                      <p class="text-reflow text-xs text-surface-700-300">{item.author}</p>
                    {/if}
                    <div class="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300">
                      {#if item.series_label}
                        <span class="badge badge-sm preset-tonal-surface tabular-nums">{item.series_label}</span>
                      {/if}
                      {#if item.read_at}
                        <span class="tabular-nums">Read {item.read_at}</span>
                      {/if}
                      {#if item.exclude_from_recommendations}
                        <span class="badge badge-sm border border-warning-500/40 preset-tonal-warning">
                          Excluded from recs
                        </span>
                      {/if}
                    </div>
                  </div>
                  <div class="shrink-0">
                    {#if item.rating !== null && item.rating > 0}
                      <StarRatingBadge rating={item.rating} />
                    {:else}
                      <span class="badge badge-sm preset-tonal-surface">Unrated</span>
                    {/if}
                  </div>
                </li>
              {/each}
            </ul>
          {:else}
            <p class="text-xs text-surface-700-300">No read books recorded yet.</p>
          {/if}
        </section>

        <!-- Shortlist -->
        <section aria-labelledby="author-bucket-shortlist-heading" data-author-bucket="shortlist">
          <div class="mb-2 flex items-center justify-between gap-2">
            <h3
              id="author-bucket-shortlist-heading"
              class="flex items-center gap-2 text-sm font-semibold text-surface-950-50"
            >
              <Bookmark size={15} aria-hidden="true" />
              <span>Shortlist</span>
              <span class="badge badge-sm preset-tonal-secondary tabular-nums">{summary.shortlist.length}</span>
            </h3>
            {#if onFilterInView && summary.shortlist.length > 0}
              <button
                type="button"
                data-author-bucket-filter="saved"
                class="btn btn-xs focus-ring min-h-8 px-2.5 text-xs preset-tonal-surface"
                onclick={() => handleFilterBucket("saved")}
              >
                Filter Shortlist
              </button>
            {/if}
          </div>
          {#if summary.shortlist.length > 0}
            <ul class="space-y-2">
              {#each summary.shortlist as book (book.id)}
                {const releaseText = $derived(formatReleaseDate(book))}
                <li
                  data-author-book-id={book.id}
                  class="flex flex-wrap items-center justify-between gap-2 rounded-container bg-surface-500/10 p-3"
                >
                  <div class="min-w-0 flex-1">
                    <p class="text-reflow text-sm font-medium text-surface-950-50">{book.title}</p>
                    {#if !isAuthor}
                      <p class="text-reflow text-xs text-surface-700-300">{book.author}</p>
                    {/if}
                    <div class="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300">
                      {#if book.release_status === "upcoming"}
                        <span
                          data-upcoming-release-badge={book.id}
                          class="badge badge-sm preset-tonal-secondary inline-flex items-center gap-1"
                        >
                          <Calendar size={12} aria-hidden="true" />
                          <span>Upcoming{releaseText ? ` · ${releaseText}` : ""}</span>
                        </span>
                      {:else if releaseText}
                        <span class="tabular-nums">{releaseText}</span>
                      {/if}
                      {#if book.series_label}
                        <span class="badge badge-sm preset-tonal-surface tabular-nums">{book.series_label}</span>
                      {/if}
                    </div>
                  </div>
                  <div class="flex shrink-0 flex-wrap items-center gap-1.5">
                    <form
                      method="POST"
                      action="?/decide"
                      {@attach enhance(enhanceDecision(`restore-${book.id}`, book.id, book.status))}
                    >
                      <ProfileField {profileId} view={activeView} />
                      <input type="hidden" name="id" value={book.id} />
                      <input type="hidden" name="status" value="recommended" />
                      <button
                        type="submit"
                        class="btn btn-xs focus-ring min-h-9 px-2.5 text-xs preset-tonal-surface"
                        aria-label={`Remove ${book.title} from Shortlist`}
                        aria-busy={isPending?.(`restore-${book.id}`) ?? false}
                      >
                        <RotateCcw size={13} aria-hidden="true" />
                        <span>Remove</span>
                      </button>
                    </form>
                  </div>
                </li>
              {/each}
            </ul>
          {:else}
            <p class="text-xs text-surface-700-300">No shortlisted books.</p>
          {/if}
        </section>

        <!-- Discover -->
        <section aria-labelledby="author-bucket-discover-heading" data-author-bucket="discover">
          <div class="mb-2 flex items-center justify-between gap-2">
            <h3
              id="author-bucket-discover-heading"
              class="flex items-center gap-2 text-sm font-semibold text-surface-950-50"
            >
              <span>Discover</span>
              <span class="badge badge-sm preset-tonal-primary tabular-nums">{summary.discover.length}</span>
            </h3>
            {#if onFilterInView && summary.discover.length > 0}
              <button
                type="button"
                data-author-bucket-filter="discover"
                class="btn btn-xs focus-ring min-h-8 px-2.5 text-xs preset-tonal-surface"
                onclick={() => handleFilterBucket("discover")}
              >
                Filter Discover
              </button>
            {/if}
          </div>
          {#if summary.discover.length > 0}
            <ul class="space-y-2">
              {#each summary.discover as book (book.id)}
                {const releaseText = $derived(formatReleaseDate(book))}
                <li
                  data-author-book-id={book.id}
                  class="flex flex-wrap items-center justify-between gap-2 rounded-container bg-surface-500/10 p-3"
                >
                  <div class="min-w-0 flex-1">
                    <p class="text-reflow text-sm font-medium text-surface-950-50">{book.title}</p>
                    {#if !isAuthor}
                      <p class="text-reflow text-xs text-surface-700-300">{book.author}</p>
                    {/if}
                    <div class="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300">
                      {#if book.release_status === "upcoming"}
                        <span
                          data-upcoming-release-badge={book.id}
                          class="badge badge-sm preset-tonal-secondary inline-flex items-center gap-1"
                        >
                          <Calendar size={12} aria-hidden="true" />
                          <span>Upcoming{releaseText ? ` · ${releaseText}` : ""}</span>
                        </span>
                      {:else if releaseText}
                        <span class="tabular-nums">{releaseText}</span>
                      {/if}
                      {#if book.series_label}
                        <span class="badge badge-sm preset-tonal-surface tabular-nums">{book.series_label}</span>
                      {/if}
                    </div>
                  </div>
                  <div class="flex shrink-0 flex-wrap items-center gap-1.5">
                    <form
                      method="POST"
                      action="?/decide"
                      {@attach enhance(enhanceDecision(`save-${book.id}`, book.id, book.status))}
                    >
                      <ProfileField {profileId} view={activeView} />
                      <input type="hidden" name="id" value={book.id} />
                      <input type="hidden" name="status" value="saved" />
                      {#if book.recommendation_run_id}
                        <input type="hidden" name="run_id" value={book.recommendation_run_id} />
                      {/if}
                      <button
                        type="submit"
                        data-author-modal-shortlist={book.id}
                        class="btn btn-xs focus-ring min-h-9 px-2.5 text-xs preset-filled-primary-500"
                        aria-label={`Shortlist ${book.title}`}
                        aria-busy={isPending?.(`save-${book.id}`) ?? false}
                      >
                        <Bookmark size={13} aria-hidden="true" />
                        <span>Shortlist</span>
                      </button>
                    </form>
                    <form
                      method="POST"
                      action="?/decide"
                      {@attach enhance(enhanceDecision(`pass-${book.id}`, book.id, book.status))}
                    >
                      <ProfileField {profileId} view={activeView} />
                      <input type="hidden" name="id" value={book.id} />
                      <input type="hidden" name="status" value="rejected" />
                      {#if book.recommendation_run_id}
                        <input type="hidden" name="run_id" value={book.recommendation_run_id} />
                      {/if}
                      <button
                        type="submit"
                        class="btn btn-icon btn-xs focus-ring min-h-9 min-w-9 preset-tonal-surface"
                        aria-label={`Pass on ${book.title}`}
                        title="Pass"
                        aria-busy={isPending?.(`pass-${book.id}`) ?? false}
                      >
                        <ThumbsDown size={14} aria-hidden="true" />
                      </button>
                    </form>
                  </div>
                </li>
              {/each}
            </ul>
          {:else}
            <p class="text-xs text-surface-700-300">No active Discover recommendations.</p>
          {/if}
        </section>

        <!-- Past Decisions -->
        <section aria-labelledby="author-bucket-decisions-heading" data-author-bucket="past_decisions">
          <div class="mb-2 flex items-center justify-between gap-2">
            <h3
              id="author-bucket-decisions-heading"
              class="flex items-center gap-2 text-sm font-semibold text-surface-950-50"
            >
              <span>Past Decisions</span>
              <span class="badge badge-sm preset-tonal-surface tabular-nums">{summary.past_decisions.length}</span>
            </h3>
            {#if onFilterInView && summary.past_decisions.length > 0}
              <button
                type="button"
                data-author-bucket-filter="decisions"
                class="btn btn-xs focus-ring min-h-8 px-2.5 text-xs preset-tonal-surface"
                onclick={() => handleFilterBucket("decisions")}
              >
                Filter Decisions
              </button>
            {/if}
          </div>
          {#if summary.past_decisions.length > 0}
            <ul class="space-y-2">
              {#each summary.past_decisions as book (book.id)}
                <li
                  data-author-book-id={book.id}
                  class="flex flex-wrap items-center justify-between gap-2 rounded-container bg-surface-500/10 p-3"
                >
                  <div class="min-w-0 flex-1">
                    <p class="text-reflow text-sm font-medium text-surface-950-50">{book.title}</p>
                    {#if !isAuthor}
                      <p class="text-reflow text-xs text-surface-700-300">{book.author}</p>
                    {/if}
                    <div class="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300">
                      <span class="badge badge-sm preset-tonal-surface">
                        {formatPastDecisionStatus(book.status)}
                      </span>
                      {#if book.series_label}
                        <span class="badge badge-sm preset-tonal-surface tabular-nums">{book.series_label}</span>
                      {/if}
                    </div>
                  </div>
                  <div class="flex shrink-0 flex-wrap items-center gap-1.5">
                    <form
                      method="POST"
                      action="?/decide"
                      {@attach enhance(enhanceDecision(`save-${book.id}`, book.id, book.status))}
                    >
                      <ProfileField {profileId} view={activeView} />
                      <input type="hidden" name="id" value={book.id} />
                      <input type="hidden" name="status" value="saved" />
                      <button
                        type="submit"
                        class="btn btn-xs focus-ring min-h-9 px-2.5 text-xs preset-tonal-primary"
                        aria-label={`Shortlist ${book.title}`}
                        aria-busy={isPending?.(`save-${book.id}`) ?? false}
                      >
                        <Bookmark size={13} aria-hidden="true" />
                        <span>Shortlist</span>
                      </button>
                    </form>
                    <form
                      method="POST"
                      action="?/decide"
                      {@attach enhance(enhanceDecision(`restore-${book.id}`, book.id, book.status))}
                    >
                      <ProfileField {profileId} view={activeView} />
                      <input type="hidden" name="id" value={book.id} />
                      <input type="hidden" name="status" value="recommended" />
                      <button
                        type="submit"
                        class="btn btn-xs focus-ring min-h-9 px-2.5 text-xs preset-tonal-surface"
                        aria-label={`Restore ${book.title} to Discover`}
                        aria-busy={isPending?.(`restore-${book.id}`) ?? false}
                      >
                        <RotateCcw size={13} aria-hidden="true" />
                        <span>Restore</span>
                      </button>
                    </form>
                  </div>
                </li>
              {/each}
            </ul>
          {:else}
            <p class="text-xs text-surface-700-300">No past decisions for this {role}.</p>
          {/if}
        </section>
        {/if}

        {#if isAuthor}
          <!-- Open Library Unread Backlist -->
          <section
            aria-labelledby="author-bucket-unread-backlist-heading"
            data-author-bucket="unread_backlist"
            class="border-t border-surface-300-700/40 pt-4"
          >
            <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
              <h3
                id="author-bucket-unread-backlist-heading"
                class="flex items-center gap-2 text-sm font-semibold text-surface-950-50"
              >
                <Library size={15} aria-hidden="true" />
                <span>Unread Backlist</span>
                {#if !backlistLoading && !backlistError && backlistStatus === "ok"}
                  <span
                    class="badge badge-sm preset-tonal-primary tabular-nums"
                    data-author-backlist-unread-count
                  >
                    {unreadBacklistCount}
                  </span>
                {/if}
              </h3>
              <span class="text-xs text-surface-700-300">Open Library</span>
            </div>

            {#if backlistShortlistError}
              <div class="mb-2" data-author-backlist-shortlist-error>
                <InlineAlert message={backlistShortlistError} size="sm" />
              </div>
            {/if}

            {#if backlistLoading}
              <div
                data-author-backlist-loading
                aria-busy="true"
                class="flex items-center gap-2 rounded-container bg-surface-500/10 p-3 text-xs text-surface-700-300"
              >
                <RefreshCw size={14} class="animate-spin" aria-hidden="true" />
                <span>Checking Open Library backlist…</span>
              </div>
            {:else if backlistError}
              <div
                data-author-backlist-error
                class="flex flex-col items-start gap-2.5 rounded-container bg-surface-500/10 p-3"
              >
                <InlineAlert message={backlistError} size="sm" />
                <button
                  type="button"
                  data-author-backlist-retry
                  class="btn btn-xs focus-ring min-h-8 px-3 text-xs preset-tonal-primary"
                  onclick={retryBacklistLoad}
                >
                  <RefreshCw size={12} aria-hidden="true" />
                  <span>Retry</span>
                </button>
              </div>
            {:else if backlistStatus === "not_found" || backlistWorks.length === 0}
              <p
                data-author-backlist-empty
                class="text-xs text-surface-700-300"
              >
                No additional works for {resolvedName} were found on Open Library.
              </p>
            {:else}
              <ul class="space-y-2" data-author-backlist-list>
                {#each backlistWorks as work (work.work_id)}
                  {const status = $derived(effectiveBacklistStatus(work))}
                  {const isSaving = $derived(Boolean(backlistShortlistPending[work.work_id]))}
                  {const recentShortlist = $derived(recentlyShortlistedWorks[work.work_id] ?? null)}
                  {const isUndoing = $derived(Boolean(backlistUndoPending[work.work_id]))}
                  <li
                    data-author-backlist-work-id={work.work_id}
                    data-author-backlist-status={status}
                    class="flex flex-wrap items-center justify-between gap-2 rounded-container bg-surface-500/10 p-3"
                  >
                    <div class="min-w-0 flex-1">
                      <p class="text-reflow text-sm font-medium text-surface-950-50">
                        {work.title}
                      </p>
                      <div class="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-surface-700-300">
                        {#if work.first_publication_year !== null}
                          <span class="tabular-nums" data-author-backlist-year>
                            {work.first_publication_year}
                          </span>
                        {/if}
                        {#if status !== "unread"}
                          <span
                            data-author-backlist-local-badge={status}
                            class={`badge badge-sm ${
                              status === "read"
                                ? "preset-tonal-success"
                                : status === "shortlist"
                                  ? "preset-tonal-secondary"
                                  : status === "discover"
                                    ? "preset-tonal-primary"
                                    : "preset-tonal-surface"
                            }`}
                          >
                            {formatBacklistLocalStatus(status)}
                          </span>
                        {/if}
                      </div>
                    </div>
                    {#if status === "unread"}
                      <div class="flex shrink-0 items-center">
                        <button
                          type="button"
                          data-author-backlist-shortlist={work.work_id}
                          aria-label={`Shortlist ${work.title}`}
                          aria-disabled={isSaving || undefined}
                          aria-busy={isSaving}
                          class="btn btn-xs focus-ring min-h-9 px-2.5 text-xs preset-filled-primary-500"
                          onclick={() => void shortlistBacklistWork(work)}
                        >
                          {#if isSaving}
                            <RefreshCw size={13} class="animate-spin" aria-hidden="true" />
                          {:else}
                            <Bookmark size={13} aria-hidden="true" />
                          {/if}
                          <span>Shortlist</span>
                        </button>
                      </div>
                    {:else if status === "shortlist" && recentShortlist}
                      <div class="flex shrink-0 items-center">
                        <button
                          type="button"
                          data-author-backlist-undo={work.work_id}
                          aria-label={`Undo shortlisting ${work.title}`}
                          aria-disabled={isUndoing || undefined}
                          aria-busy={isUndoing}
                          class="btn btn-xs focus-ring min-h-9 px-2.5 text-xs preset-tonal-primary"
                          onclick={() => void undoBacklistShortlist(work, recentShortlist)}
                        >
                          {#if isUndoing}
                            <RefreshCw size={13} class="animate-spin" aria-hidden="true" />
                          {:else}
                            <RotateCcw size={13} aria-hidden="true" />
                          {/if}
                          <span>Undo</span>
                        </button>
                      </div>
                    {/if}
                  </li>
                {/each}
              </ul>

              {#if backlistLoadMoreError}
                <div class="mt-2" data-author-backlist-load-more-error>
                  <InlineAlert message={backlistLoadMoreError} size="sm" />
                </div>
              {/if}

              {#if backlistHasMore}
                <div class="mt-3 flex items-center justify-between gap-2">
                  <button
                    type="button"
                    data-author-backlist-load-more
                    aria-disabled={backlistLoadingMore || undefined}
                    aria-busy={backlistLoadingMore}
                    class="btn btn-xs focus-ring min-h-9 px-3 text-xs preset-tonal-surface"
                    onclick={() => void loadMoreBacklist()}
                  >
                    {#if backlistLoadingMore}
                      <RefreshCw size={13} class="animate-spin" aria-hidden="true" />
                      <span>Loading more…</span>
                    {:else}
                      <span>Load more works</span>
                    {/if}
                  </button>
                  {#if backlistTotalWorks > backlistWorks.length}
                    <span class="text-xs text-surface-700-300 tabular-nums">
                      Showing {backlistWorks.length} of {backlistTotalWorks}
                    </span>
                  {/if}
                </div>
              {/if}
            {/if}
          </section>
        {/if}
      </div>
    {/if}
  </div>
</ModalDialog>
