<script lang="ts">
  import { enhance, type SubmitFunction } from "$app/forms";
  import { onDestroy, tick, untrack } from "svelte";
  import { fade, fly } from "svelte/transition";
  import {
    BookOpen,
    Check,
    CircleQuestionMark,
    Library,
    RefreshCw,
    Search,
    X,
  } from "@lucide/svelte";
  import FormField from "#lib/components/FormField.svelte";
  import ModalDialog from "#lib/components/ModalDialog.svelte";
  import ProfileField from "#lib/components/ProfileField.svelte";
  import StatusRegion from "#lib/components/StatusRegion.svelte";
  import type { FocusTarget } from "#lib/actions/modal-focus.js";
  import {
    clientFetchErrorMessage,
    payloadErrorMessage,
  } from "#lib/client-errors.js";
  import { focusFirstInvalidControl } from "#lib/form-errors.js";
  import {
    captureRetryFocusContext,
    parkRetryFocusTarget,
    reconcileRetryFocusAfterUpdate,
  } from "#lib/pending-focus.js";
  import {
    buildLibrarrDownloadPayload,
    canRetryLibrarrSearch,
    defaultLibrarrQueryForBook,
    doesLibrarrResultShareBookWork,
    finalizeLibrarrStreamState,
    isLibrarrQueryDetachedFromBook,
    isLibrarrResultDetachedFromBook,
    librarrFormatChangeAction,
    librarrResultIdentity,
    readLibrarrSearchStream,
    resolveLibrarrResultFormat,
    shouldShowLibrarrEmptyBanner,
    type LibrarrResult,
  } from "#lib/librarr-stream.js";
  import {
    formatLibrarrHandoffSummary,
    type LibrarrHandoffRecord,
  } from "#lib/librarr.js";
  import { formatLibrarrSearchStatus } from "#lib/live-status.js";
  import { createLibrarrWaitlistSubmit } from "#lib/librarr-waitlist-form-action.js";
  import type {
    ActionResponseData,
    MediaType,
    OptimisticChange,
  } from "./types.js";

  let {
    open,
    book,
    searchTrigger,
    configuredMediaType,
    opener = undefined,
    resolveLibrarrFallback = undefined,
    profileId = undefined,
    view = undefined,
    profileHeaders,
    getRunId,
    isPending = undefined,
    submitLibrarrWaitlist = undefined,
    getEpoch = undefined,
    isModalOpen = undefined,
    setPending = undefined,
    startOptimisticWaitlist = undefined,
    flushTelemetry = undefined,
    onBeforeWaitlistReload = undefined,
    reloadWorkspace = undefined,
    onWaitlistSuccess = undefined,
    recordBookEvent,
    announceActionSuccess,
    announceActionError = undefined,
    onBookImported,
    onBulkFinished,
    motionDuration,
    motionDelay,
    onClose,
  }: {
    open: boolean;
    book: { id: number; title: string; author: string; status?: string } | null;
    searchTrigger: number;
    configuredMediaType: MediaType;
    opener?: Element | null;
    resolveLibrarrFallback?: () => FocusTarget[];
    profileId?: string;
    view?: string;
    profileHeaders: Record<string, string>;
    getRunId: (bookId: number) => string;
    isPending?: (key: string) => boolean;
    submitLibrarrWaitlist?: (
      bookId: number,
      callbacks: {
        setError: (message: string) => void;
        setMessage?: (message: string) => void;
        onClose?: () => void;
      },
    ) => SubmitFunction;
    getEpoch?: () => number;
    isModalOpen?: () => boolean;
    setPending?: (key: string, pending: boolean) => void;
    startOptimisticWaitlist?: (formData: FormData) => OptimisticChange | void;
    flushTelemetry?: () => Promise<void> | void;
    onBeforeWaitlistReload?: () => void;
    reloadWorkspace?: () => Promise<void>;
    onWaitlistSuccess?: (
      bookId: number,
      responseData?: ActionResponseData,
    ) => void;
    recordBookEvent: (
      candidateId: number,
      eventType: "librarr_search",
      metadata?: Record<string, unknown>,
      explicitRunId?: string,
    ) => void;
    announceActionSuccess: (message: string) => void;
    announceActionError?: (message: string) => void;
    onBookImported?: (
      candidate?: { id?: unknown; status?: unknown; saved_at?: unknown },
      options?: { detached?: boolean },
    ) => void;
    onBulkFinished?: () => void;
    motionDuration: (duration: number) => number;
    motionDelay: (index: number, step?: number) => number;
    onClose: () => void;
  } = $props();

  let librarrQuery = $state(
    untrack(() => defaultLibrarrQueryForBook(book)),
  );
  let librarrSearchedQuery = $state(
    untrack(() => defaultLibrarrQueryForBook(book)),
  );
  let librarrMediaType = $state<MediaType>(untrack(() => configuredMediaType));
  let librarrSearchedMediaType = $state<MediaType>(
    untrack(() => configuredMediaType),
  );
  let librarrResults = $state<LibrarrResult[]>([]);
  let librarrSearchState = $state<"idle" | "searching" | "ready" | "error">(
    "idle",
  );
  let librarrQueryError = $state("");
  let librarrSearchError = $state("");
  let librarrQueryInvalid = $state(false);
  let librarrStatusSeq = $state(0);
  let librarrWaitlistError = $state("");
  let librarrSearchMessage = $state("");
  let librarrSearchMessageSeq = $state(0);
  let localWaitlistPending = $state(false);
  let librarrAddingKey = $state<string | null>(null);
  let librarrBulkAdding = $state(false);
  let librarrAdded = $state<Set<string>>(new Set());
  let persistedHandoffs = $state<LibrarrHandoffRecord[]>([]);
  let persistedRequestedIdentities = $state<Set<string>>(new Set());
  let handoffsAbortController: AbortController | null = null;
  let searchInputEl = $state<HTMLInputElement | null>(null);
  let searchSubmitButtonEl = $state<HTMLButtonElement | null>(null);
  let searchErrorContainerEl = $state<HTMLDivElement | null>(null);
  let librarrSearchAbortController: AbortController | null = null;
  let librarrSearchFormEl = $state<HTMLFormElement | null>(null);
  let handledSearchTrigger = -1;

  function setLibrarrModalMessage(next: string) {
    if (next.trim()) {
      librarrSearchMessageSeq += 1;
    }
    librarrSearchMessage = next;
  }

  const librarrQueryDetached = $derived(
    Boolean(book) &&
      (isLibrarrQueryDetachedFromBook(librarrQuery, book) ||
        (librarrSearchedQuery !== "" &&
          isLibrarrQueryDetachedFromBook(librarrSearchedQuery, book))),
  );
  const librarrAllResultsDivergent = $derived(
    Boolean(book) &&
      librarrResults.length > 0 &&
      librarrResults.every((result) => !doesLibrarrResultShareBookWork(result, book)),
  );
  const librarrWaitlistAllowed = $derived(
    Boolean(book) && !librarrQueryDetached && !librarrAllResultsDivergent,
  );

  const waitlistFormatLabel = $derived(
    librarrMediaType === "ebook" ? "ebook" : "audiobook",
  );
  const waitlistPending = $derived(
    book
      ? isPending
        ? isPending(`import-${book.id}`)
        : localWaitlistPending
      : false,
  );
  const handoffPending = $derived(
    waitlistPending || librarrAddingKey !== null || librarrBulkAdding,
  );
  const waitlistDisabled = $derived(handoffPending);
  let destroyed = false;

  function isModalStillOpen(): boolean {
    return !destroyed && (isModalOpen ? isModalOpen() : open);
  }

  function resetToBookQuery() {
    if (!book) return;
    const restored = defaultLibrarrQueryForBook(book);
    librarrQuery = restored;
    librarrSearchedQuery = restored;
    librarrQueryInvalid = false;
    librarrQueryError = "";
    librarrSearchError = "";
    librarrWaitlistError = "";
    setLibrarrModalMessage("");
    void searchLibrarr();
  }

  function handleQueryInput() {
    if (librarrQueryError) librarrQueryError = "";
    if (librarrQueryInvalid && librarrQuery.trim().length >= 2) {
      librarrQueryInvalid = false;
      librarrSearchError = "";
      if (librarrSearchState === "error") {
        librarrSearchState = "idle";
      }
    }
  }

  function buildWaitlistSubmit(bookId: number): SubmitFunction {
    const callbacks = {
      setError: (message: string) => {
        if (!isModalStillOpen() && message) {
          announceActionError?.(message);
          return;
        }
        librarrWaitlistError = message;
      },
      onClose: closeModal,
    };
    if (submitLibrarrWaitlist) {
      return submitLibrarrWaitlist(bookId, callbacks);
    }
    const expectedEpoch = getEpoch?.();
    return createLibrarrWaitlistSubmit<ActionResponseData>({
      bookId,
      isPending: isPending ?? (() => localWaitlistPending),
      setError: (message) => {
        if (expectedEpoch !== undefined && getEpoch && getEpoch() !== expectedEpoch) {
          return;
        }
        callbacks.setError(message);
      },
      announceToast: (message, { appliedByFormUpdate }) => {
        if (expectedEpoch !== undefined && getEpoch && getEpoch() !== expectedEpoch) {
          return;
        }
        if (!appliedByFormUpdate || !onWaitlistSuccess) {
          announceActionSuccess(message);
        }
      },
      onClose: () => {
        if (expectedEpoch !== undefined && getEpoch && getEpoch() !== expectedEpoch) {
          return;
        }
        closeModal();
      },
      setPending: (key, pending) => {
        if (setPending) {
          setPending(key, pending);
        } else {
          localWaitlistPending = pending;
        }
      },
      startOptimistic: startOptimisticWaitlist,
      flushTelemetry,
      onBeforeReload: onBeforeWaitlistReload,
      reloadWorkspace,
      onSuccess: (responseData) => {
        if (expectedEpoch !== undefined && getEpoch && getEpoch() !== expectedEpoch) {
          return;
        }
        if (onWaitlistSuccess) {
          onWaitlistSuccess(bookId, responseData);
          return;
        }
        const updated = responseData?.delta?.books?.[0];
        onBookImported?.(updated ?? { id: bookId, status: "imported" });
      },
    });
  }

  function abortActiveSearch() {
    librarrSearchAbortController?.abort();
    librarrSearchAbortController = null;
  }

  function abortActiveHandoffsFetch() {
    handoffsAbortController?.abort();
    handoffsAbortController = null;
  }

  function closeModal() {
    abortActiveSearch();
    abortActiveHandoffsFetch();
    onClose();
  }

  function handleClose() {
    if (handoffPending) return;
    closeModal();
  }

  onDestroy(() => {
    destroyed = true;
    abortActiveSearch();
    abortActiveHandoffsFetch();
  });

  async function loadPersistedHandoffs(candidateId: number | null | undefined) {
    abortActiveHandoffsFetch();
    const controller = new AbortController();
    handoffsAbortController = controller;
    try {
      const params = new URLSearchParams();
      if (typeof candidateId === "number" && candidateId > 0) {
        params.set("candidate_id", String(candidateId));
      }
      const suffix = params.toString() ? `?${params.toString()}` : "";
      const response = await fetch(`/api/librarr/handoffs${suffix}`, {
        headers: profileHeaders,
        signal: controller.signal,
      });
      if (handoffsAbortController !== controller || !response.ok) return;
      const payload = (await response.json().catch(() => null)) as {
        handoffs?: unknown;
        result_identities?: unknown;
      } | null;
      if (handoffsAbortController !== controller || !payload) return;
      const nextHandoffs = Array.isArray(payload.handoffs)
        ? payload.handoffs.filter(
            (item): item is LibrarrHandoffRecord =>
              Boolean(item && typeof item === "object" && !Array.isArray(item)),
          )
        : [];
      const nextIdentities = new Set<string>(persistedRequestedIdentities);
      if (Array.isArray(payload.result_identities)) {
        for (const item of payload.result_identities) {
          if (typeof item === "string" && item.trim()) {
            nextIdentities.add(item.trim().toLocaleLowerCase());
          }
        }
      }
      for (const item of nextHandoffs) {
        const undelivered =
          item.delivery_status === "failed" || item.delivery_status === "missing";
        if (
          !undelivered &&
          typeof item.result_identity === "string" &&
          item.result_identity.trim()
        ) {
          nextIdentities.add(item.result_identity.trim().toLocaleLowerCase());
        }
      }
      persistedHandoffs = nextHandoffs;
      persistedRequestedIdentities = nextIdentities;
    } catch {
      // Non-fatal: keep local state if offline or mocked in unit tests.
    } finally {
      if (handoffsAbortController === controller) {
        handoffsAbortController = null;
      }
    }
  }

  function resultText(result: LibrarrResult, keys: string[], fallback: string) {
    for (const key of keys) {
      const value = result[key];
      if (typeof value === "string" && value.trim()) return value.trim();
      if (typeof value === "number") return String(value);
      if (Array.isArray(value)) {
        const values = value
          .filter(
            (item) => typeof item === "string" || typeof item === "number",
          )
          .map(String)
          .filter(Boolean);
        if (values.length) return values.join(", ");
      }
      if (value && typeof value === "object") {
        for (const nestedKey of ["url", "href", "name", "title"]) {
          const nested = (value as Record<string, unknown>)[nestedKey];
          if (typeof nested === "string" && nested.trim()) return nested.trim();
        }
      }
    }
    return fallback;
  }

  function resultCover(result: LibrarrResult) {
    const value = resultText(
      result,
      ["cover_url", "coverUrl", "cover", "image", "thumbnail", "poster"],
      "",
    );
    try {
      const parsed = new URL(value);
      return ["http:", "https:"].includes(parsed.protocol) ? parsed.href : "";
    } catch {
      return "";
    }
  }

  function resultTitle(result: LibrarrResult) {
    return resultText(result, ["title", "name"], "Untitled result");
  }

  function resultAuthor(result: LibrarrResult) {
    return resultText(
      result,
      ["author", "authors", "artist"],
      "Author unavailable",
    );
  }

  function resultFormat(result: LibrarrResult) {
    return resolveLibrarrResultFormat(result, librarrSearchedMediaType);
  }

  function resultScore(result: LibrarrResult) {
    const value = result.score;
    return typeof value === "number" && Number.isFinite(value)
      ? Math.max(0, Math.min(100, value))
      : null;
  }

  const allHighConfidenceLibrarrResults = $derived(
    librarrResults
      .map((result, index) => ({ result, index, score: resultScore(result) }))
      .filter(
        (item): item is { result: LibrarrResult; index: number; score: number } =>
          item.score !== null && item.score >= 90,
      ),
  );

  function isResultRequested(result: LibrarrResult): boolean {
    const identity = resultIdentity(result);
    return librarrAdded.has(identity) || persistedRequestedIdentities.has(identity);
  }

  const highConfidenceLibrarrResults = $derived(
    allHighConfidenceLibrarrResults.filter(
      (item) => !isResultRequested(item.result),
    ),
  );

  const visibleBookHandoffSummaries = $derived.by(() => {
    if (!book || librarrQueryDetached || persistedHandoffs.length === 0) {
      return [] as string[];
    }
    const seen = new Set<string>();
    const summaries: string[] = [];
    for (const item of persistedHandoffs) {
      const label = formatLibrarrHandoffSummary(item);
      if (label && !seen.has(label)) {
        seen.add(label);
        summaries.push(label);
      }
    }
    return summaries;
  });

  const librarrStatusMessage = $derived(
    formatLibrarrSearchStatus({
      state: librarrSearchState,
      resultCount: librarrResults.length,
      mediaType: librarrSearchedMediaType,
          errorMessage: librarrQueryInvalid
            ? (librarrQueryError || librarrSearchError)
            : undefined,
    }),
  );

  const librarrSearchImmediate = $derived(
    librarrSearchState === "ready" ||
      (librarrSearchState === "error" && librarrQueryInvalid) ||
      (librarrSearchState === "searching" && librarrResults.length === 0),
  );

  function resultIdentity(result: LibrarrResult) {
    return librarrResultIdentity(result, librarrSearchedMediaType);
  }

  function resultKey(result: LibrarrResult, index: number) {
    return `${resultIdentity(result)}-${index}`;
  }

  function moveFocusBeforeSearchErrorUnmount(): HTMLElement | null {
    if (
      typeof document !== "undefined" &&
      searchErrorContainerEl &&
      document.activeElement instanceof Node &&
      searchErrorContainerEl.contains(document.activeElement)
    ) {
      const target = searchSubmitButtonEl ?? searchInputEl;
      target?.focus();
      return target;
    }
    return null;
  }

  function handleLibrarrMediaTypeChange(event: Event) {
    const nextMediaType: MediaType =
      (event.currentTarget as HTMLSelectElement).value === "ebook"
        ? "ebook"
        : "audiobook";
    librarrMediaType = nextMediaType;
    abortActiveSearch();
    const action = librarrFormatChangeAction(librarrQuery, nextMediaType);
    if (action.shouldSearch) {
      void searchLibrarr();
      return;
    }
    moveFocusBeforeSearchErrorUnmount();
    librarrSearchedMediaType = action.searchedMediaType;
    librarrResults = [];
    librarrSearchState = action.state;
    librarrQueryInvalid = false;
    librarrQueryError = "";
    librarrSearchError = "";
    librarrWaitlistError = "";
    setLibrarrModalMessage("");
  }

  function getLibrarrDialogElement(): HTMLElement | null {
    if (typeof document === "undefined") return null;
    return document.querySelector<HTMLElement>(
      'dialog[open][aria-labelledby="librarr-search-title"]',
    );
  }

  async function searchLibrarr(options: { fromRetry?: boolean } = {}) {
    const query = librarrQuery.trim();
    const dialogScope = options.fromRetry ? getLibrarrDialogElement() : null;
    const focusContext = options.fromRetry
      ? captureRetryFocusContext({ scope: dialogScope })
      : null;
    abortActiveSearch();
    if (query.length < 2) {
      librarrResults = [];
      librarrQueryInvalid = true;
      librarrStatusSeq += 1;
      librarrSearchState = "error";
      librarrQueryError = "Enter at least two characters.";
      librarrSearchError = "";
      librarrWaitlistError = "";
      setLibrarrModalMessage("");
      await tick();
      focusFirstInvalidControl(librarrSearchFormEl);
      return;
    }
    const parkedRetryTarget = moveFocusBeforeSearchErrorUnmount();
    if (focusContext && parkedRetryTarget) {
      focusContext.parkedTarget = parkedRetryTarget;
    }
    const searchedMediaType = librarrMediaType;
    librarrSearchedMediaType = searchedMediaType;
    librarrSearchedQuery = query;
    const controller = new AbortController();
    librarrSearchAbortController = controller;
    librarrResults = [];
    librarrQueryInvalid = false;
    librarrQueryError = "";
    librarrSearchState = "searching";
    librarrSearchError = "";
    librarrWaitlistError = "";
    setLibrarrModalMessage("");
    if (focusContext) {
      void tick().then(() => {
        if (!open || librarrSearchAbortController !== controller) return;
        const activeDialog = getLibrarrDialogElement();
        parkRetryFocusTarget(
          focusContext,
          ["[data-librarr-search-submit]", "[data-modal-initial-focus]"],
          activeDialog,
        );
      });
    }
    let settledForFocus = false;
    try {
      const params = new URLSearchParams({
        q: query,
        media_type: searchedMediaType,
      });
      if (book && !isLibrarrQueryDetachedFromBook(query, book)) {
        recordBookEvent(book.id, "librarr_search", { query });
      }
      let response = await fetch(`/api/librarr/search/stream?${params.toString()}`, {
        headers: { accept: "text/event-stream", ...profileHeaders },
        signal: controller.signal,
      });
      if (librarrSearchAbortController !== controller) return;
      const isEventStream = response.headers
        .get("content-type")
        ?.toLowerCase()
        .startsWith("text/event-stream");
      const streamUnsupported =
        [404, 405, 501].includes(response.status) ||
        (response.ok && !isEventStream);
      if (streamUnsupported) {
        await response.body?.cancel().catch(() => {});
        response = await fetch(`/api/librarr/search?${params.toString()}`, {
          headers: profileHeaders,
          signal: controller.signal,
        });
        if (librarrSearchAbortController !== controller) return;
        const payload = (await response.json().catch(() => ({}))) as {
          results?: unknown[];
          message?: string;
          detail?: string;
        };
        if (!response.ok)
          throw new Error(payloadErrorMessage(payload, "Librarr search failed."));
        librarrResults = Array.isArray(payload.results)
          ? payload.results.filter((item): item is LibrarrResult =>
              Boolean(item && typeof item === "object" && !Array.isArray(item)),
            )
          : [];
        if (librarrSearchAbortController === controller) {
          librarrSearchState = "ready";
          settledForFocus = true;
        }
      } else {
        if (!response.ok) {
          const payload = (await response.json().catch(() => ({}))) as {
            message?: string;
            detail?: string;
          };
          throw new Error(payloadErrorMessage(payload, "Librarr search failed."));
        }
        if (!isEventStream) throw new Error("Librarr did not return a search stream.");
        const progress = await readLibrarrSearchStream(response, (results) => {
          if (librarrSearchAbortController === controller) librarrResults = results;
        });
        if (librarrSearchAbortController !== controller) return;
        const outcome = finalizeLibrarrStreamState(
          progress.completed,
          librarrResults.length,
        );
        librarrSearchState = outcome.state;
        librarrSearchError = outcome.error;
        settledForFocus = true;
      }
    } catch (error) {
      if (controller.signal.aborted || librarrSearchAbortController !== controller) return;
      librarrSearchState = "error";
      librarrSearchError = clientFetchErrorMessage(
        error,
        "Librarr search failed.",
      );
      settledForFocus = true;
    } finally {
      if (librarrSearchAbortController === controller) {
        librarrSearchAbortController = null;
      }
      if (focusContext && settledForFocus && open) {
        await tick();
        if (open) {
          const activeDialog = getLibrarrDialogElement();
          reconcileRetryFocusAfterUpdate({
            context: focusContext,
            outcome: librarrSearchState === "error" ? "error" : "ready",
            retryTargets: [
              "[data-librarr-retry]",
              "[data-librarr-search-submit]",
              "[data-modal-initial-focus]",
            ],
            recoveryTargets: [
              '[data-librarr-result-action]:not([aria-disabled="true"])',
              '[data-librarr-waitlist-submit]:not([aria-disabled="true"])',
              "[data-modal-initial-focus]",
              "[data-librarr-search-submit]",
            ],
            scope: activeDialog,
          });
        }
      }
    }
  }

  async function addLibrarrResult(
    result: LibrarrResult,
    _index: number,
    closeAfter = true,
  ): Promise<"added" | "already_added" | "failed"> {
    const identity = resultIdentity(result);
    if (isResultRequested(result)) {
      return "already_added";
    }
    if (
      waitlistPending ||
      (closeAfter && (librarrAddingKey !== null || librarrBulkAdding))
    ) {
      return "failed";
    }
    librarrAddingKey = identity;
    librarrAdded = new Set([...librarrAdded, identity]);
    librarrQueryInvalid = false;
    librarrQueryError = "";
    librarrSearchError = "";
    librarrWaitlistError = "";
    setLibrarrModalMessage("");
    const expectedProfile = profileHeaders["x-bookward-profile"] ?? "";
    try {
      // The chosen result decides, so rewording the search still shortlists this book.
      const detachedDownload = isLibrarrResultDetachedFromBook(result, book);
      const runId = !detachedDownload && book ? getRunId(book.id) : undefined;
      const response = await fetch("/api/librarr/download", {
        method: "POST",
        headers: { "content-type": "application/json", ...profileHeaders },
        body: JSON.stringify(
          buildLibrarrDownloadPayload(
            librarrSearchedMediaType,
            result,
            detachedDownload ? undefined : book?.id,
            runId,
          ),
        ),
      });
      const payload = (await response.json().catch(() => ({}))) as {
        candidate?: { id?: unknown; status?: unknown; saved_at?: unknown };
        handoff?: LibrarrHandoffRecord;
        message?: string;
        detail?: string;
      };
      if ((profileHeaders["x-bookward-profile"] ?? "") !== expectedProfile) {
        return "failed";
      }
      if (!response.ok)
        throw new Error(payloadErrorMessage(payload, "Librarr could not add that book."));
      persistedRequestedIdentities = new Set([
        ...persistedRequestedIdentities,
        identity,
      ]);
      if (!detachedDownload && payload.handoff) {
        persistedHandoffs = [payload.handoff, ...persistedHandoffs];
      }
      onBookImported?.(
        detachedDownload ? undefined : payload.candidate,
        { detached: detachedDownload },
      );
      if (closeAfter) {
        closeModal();
        await tick();
        announceActionSuccess(`${resultTitle(result)} added to Librarr.`);
      } else if (!librarrBulkAdding) {
        setLibrarrModalMessage(`${resultTitle(result)} added to Librarr.`);
      }
      return "added";
    } catch (error) {
      const nextAdded = new Set(librarrAdded);
      nextAdded.delete(identity);
      librarrAdded = nextAdded;
      if ((profileHeaders["x-bookward-profile"] ?? "") !== expectedProfile) {
        return "failed";
      }
      const message = clientFetchErrorMessage(
        error,
        "Librarr could not add that book.",
      );
      if (!isModalStillOpen() && message) {
        if (!librarrBulkAdding) {
          announceActionError?.(message);
        }
      } else {
        librarrSearchError = message;
      }
      return "failed";
    } finally {
      if (librarrAddingKey === identity) librarrAddingKey = null;
    }
  }

  async function addHighConfidenceLibrarrResults() {
    if (
      !highConfidenceLibrarrResults.length ||
      waitlistPending ||
      librarrAddingKey !== null ||
      librarrBulkAdding
    )
      return;
    const expectedProfile = profileHeaders["x-bookward-profile"] ?? "";
    librarrBulkAdding = true;
    librarrQueryInvalid = false;
    librarrQueryError = "";
    librarrSearchError = "";
    librarrWaitlistError = "";
    setLibrarrModalMessage("");
    let added = 0;
    let alreadyAdded = 0;
    let failed = 0;
    const pendingMatches = [...highConfidenceLibrarrResults];
    for (const item of pendingMatches) {
      const outcome = await addLibrarrResult(item.result, item.index, false);
      if (outcome === "added") added += 1;
      else if (outcome === "already_added") alreadyAdded += 1;
      else failed += 1;
    }
    librarrBulkAdding = false;
    if ((profileHeaders["x-bookward-profile"] ?? "") !== expectedProfile) {
      return;
    }
    if (failed) {
      const summaryMessage = `${failed} match${failed === 1 ? "" : "es"} could not be added. Review the remaining results and try again.`;
      if (!isModalStillOpen()) {
        announceActionError?.(summaryMessage);
      } else {
        setLibrarrModalMessage(
          added
            ? `${added} high-confidence match${added === 1 ? "" : "es"} added.`
            : alreadyAdded
              ? `${alreadyAdded} high-confidence match${alreadyAdded === 1 ? "" : "es"} already added.`
              : "No high-confidence matches were added.",
        );
        librarrSearchError = summaryMessage;
      }
      if (added) {
        onBulkFinished?.();
      }
    } else if (added || alreadyAdded) {
      const completedCount = added || alreadyAdded;
      closeModal();
      await tick();
      announceActionSuccess(
        `${completedCount} high-confidence match${completedCount === 1 ? "" : "es"} added to Librarr.`,
      );
    }
  }

  $effect(() => {
    if (!open) {
      abortActiveSearch();
      abortActiveHandoffsFetch();
      return;
    }
    const currentTrigger = searchTrigger;
    const currentBook = book;
    const defaultMediaType = untrack(() => configuredMediaType);
    if (currentTrigger === handledSearchTrigger) return;
    handledSearchTrigger = currentTrigger;
    untrack(() => {
      const initialQuery = defaultLibrarrQueryForBook(currentBook);
      librarrQuery = initialQuery;
      librarrSearchedQuery = initialQuery;
      librarrMediaType = defaultMediaType;
      librarrSearchedMediaType = defaultMediaType;
      librarrResults = [];
      librarrQueryInvalid = false;
      librarrQueryError = "";
      librarrSearchState = "idle";
      librarrSearchError = "";
      librarrWaitlistError = "";
      setLibrarrModalMessage("");
      librarrAdded = new Set();
      persistedHandoffs = [];
      void loadPersistedHandoffs(currentBook?.id);
      void searchLibrarr();
    });
  });
</script>

{#if open}
  <ModalDialog
    {open}
    closeOnBackdrop={!handoffPending}
    {opener}
    fallback={resolveLibrarrFallback}
    ariaLabelledby="librarr-search-title"
    onClose={handleClose}
    class="card max-h-[min(44rem,calc(100dvh-2rem))] w-[min(42rem,calc(100vw-2rem))] preset-filled-surface-50-950 shadow-2xl shadow-surface-950/30 [@media(min-height:28rem)]:flex [@media(min-height:28rem)]:flex-col [@media(min-height:28rem)]:overflow-y-hidden"
  >
    <div
      class="flex shrink-0 items-start justify-between gap-4 border-b border-surface-200-800 p-4 sm:p-6"
    >
      <div class="min-w-0">
        <p class="text-sm font-medium text-primary-700-300">
          Librarr search
        </p>
        <h2
          id="librarr-search-title"
          class="text-reflow mt-1 text-2xl font-semibold tracking-tight text-surface-950-50"
        >
          Find a book to add
        </h2>
        <p class="text-reflow mt-1 text-sm text-surface-700-300">
          {book?.title} · {book?.author}
        </p>
      </div>
      <button
        type="button"
        class="btn btn-icon btn-sm min-h-9 min-w-9 shrink-0 preset-tonal-surface"
        aria-label="Close Librarr search"
        aria-disabled={handoffPending}
        onclick={handleClose}><X size={17} /></button
      >
    </div>
    <div class="min-w-0 p-4 sm:p-6 [@media(min-height:28rem)]:max-h-[calc(100dvh-11rem)] [@media(min-height:28rem)]:min-h-0 [@media(min-height:28rem)]:flex-1 [@media(min-height:28rem)]:overflow-y-auto">
      <form
        bind:this={librarrSearchFormEl}
        novalidate
        class="flex flex-col gap-3 sm:flex-row sm:items-start"
        onsubmit={(event) => {
          event.preventDefault();
          void searchLibrarr();
        }}
      >
        <FormField
          id="librarr-search-query"
          class="min-w-0 flex-1 grid gap-1.5"
          hint="Enter at least two characters to search by title or author."
          error={librarrQueryError}
          errorRole={librarrQueryInvalid ? null : "alert"}
          describedBy={librarrSearchError ? "librarr-search-error" : undefined}
        >
          {#snippet children(field)}
            <label
              for="librarr-search-query"
              class="input flex min-h-12 min-w-0 flex-1 cursor-text items-center gap-2 py-0!"
            >
              <span class="sr-only">Search Librarr by title or author</span>
              <Search size={17} class="shrink-0 text-surface-700-300" aria-hidden="true" /><input
                {...field}
                class="input-ghost min-h-12 min-w-0 flex-1 self-stretch"
                minlength="2"
                data-modal-initial-focus
                bind:value={librarrQuery}
                oninput={handleQueryInput}
                aria-label="Search Librarr by title or author"
                placeholder="Search title or author"
              />
            </label>
          {/snippet}
        </FormField>
        <label class="sr-only" for="librarr-media-type">Format</label
        ><select
          id="librarr-media-type"
          class="select min-h-12 sm:mx-1 sm:w-40"
          bind:value={librarrMediaType}
          onchange={handleLibrarrMediaTypeChange}
          ><option value="audiobook">Audiobook</option><option value="ebook"
            >Ebook</option
          ></select
        >
        <button
          bind:this={searchSubmitButtonEl}
          type="submit"
          data-librarr-search-submit
          class="btn btn-reflow min-h-12 preset-filled-primary-500"
          aria-busy={librarrSearchState === "searching"}
          >{#if librarrSearchState === "searching"}<RefreshCw
              size={16}
              class="animate-spin"
            />{:else}<Search size={16} />{/if} Search</button
        >
      </form>
      <StatusRegion
        message={librarrStatusMessage}
        contextKey={`librarr-status-${librarrStatusSeq}`}
        immediate={librarrSearchImmediate}
        announceOnMount
      />
      <StatusRegion
        message={librarrSearchMessage}
        contextKey={`librarr-msg-${librarrSearchMessageSeq}`}
        immediate
        announceOnMount
      />
      {#if visibleBookHandoffSummaries.length > 0}<div
          data-librarr-handoff-banner
          class="mt-4 flex flex-wrap items-center gap-2 rounded-container preset-tonal-secondary p-3 text-sm"
        >
          <Check size={16} class="shrink-0 text-secondary-700-300" aria-hidden="true" />
          <div class="min-w-0 flex-1">
            <span class="font-medium text-surface-950-50">Previously sent to Librarr:</span>
            <span class="ml-1 text-reflow text-surface-800-200">{visibleBookHandoffSummaries.join(" · ")}</span>
          </div>
        </div>{/if}
      {#if book && librarrQueryDetached}<div
          data-librarr-detached-notice
          class="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-container bg-surface-500/10 p-3 text-sm"
        >
          <span class="text-reflow min-w-0 flex-1 basis-[10rem] text-surface-700-300"
            >Searching outside <strong class="font-medium text-surface-950-50">{book.title}</strong>. Only adding this book will shortlist it.</span
          >
          <button
            type="button"
            data-librarr-reset-query
            class="btn btn-sm btn-reflow min-h-9 shrink-0 preset-tonal-primary"
            onclick={resetToBookQuery}
          >
            <RefreshCw size={14} /> Reset search
          </button>
        </div>{/if}
      {#if librarrSearchMessage}<div
          in:fly={{ y: -8, duration: motionDuration(180) }}
          class="mt-4 flex items-center gap-2 preset-tonal-success p-3 text-sm"
        >
          <Check size={16} class="shrink-0" aria-hidden="true" />
          <span class="text-reflow">{librarrSearchMessage}</span>
        </div>{/if}
      {#if librarrSearchError}<div
          id="librarr-search-error"
          bind:this={searchErrorContainerEl}
          in:fly={{ y: -8, duration: motionDuration(180) }}
          class="mt-4 flex flex-wrap items-center justify-between gap-3 preset-tonal-error p-3 text-sm"
          role={librarrQueryInvalid ? undefined : "alert"}
        >
          <div class="flex min-w-0 flex-1 items-start gap-2">
            <CircleQuestionMark size={16} class="mt-0.5 shrink-0" aria-hidden="true" />
            <span class="text-reflow">{librarrSearchError}</span>
          </div>
          {#if canRetryLibrarrSearch(librarrSearchState, librarrQuery)}
            <button
              type="button"
              data-librarr-retry
              class="btn btn-sm min-h-9 shrink-0 preset-tonal-surface"
              onclick={() => void searchLibrarr({ fromRetry: true })}
            >
              <RefreshCw size={14} /> Retry
            </button>
          {/if}
        </div>{/if}
      {#if librarrWaitlistError}<div
          id="librarr-waitlist-error"
          in:fly={{ y: -8, duration: motionDuration(180) }}
          class="mt-4 flex items-start gap-2 preset-tonal-error p-3 text-sm"
          role="alert"
        >
          <CircleQuestionMark size={16} class="mt-0.5 shrink-0" aria-hidden="true" />
          <span class="text-reflow">{librarrWaitlistError}</span>
        </div>{/if}
      {#if librarrSearchState === "searching" && librarrResults.length === 0}
        <div
          in:fade={{ duration: motionDuration(160) }}
          class="grid min-h-48 place-items-center text-sm text-surface-700-300"
        >
          <RefreshCw size={22} class="animate-spin text-primary-500" /> Searching
          Librarr…
        </div>
      {:else if librarrSearchState === "searching"}
        <div
          class="mt-4 flex items-center gap-2 text-sm text-surface-700-300"
        >
          <RefreshCw size={15} class="animate-spin text-primary-500" />
          Searching Librarr… {librarrResults.length} matches so far
        </div>
      {/if}
      {#if shouldShowLibrarrEmptyBanner(librarrSearchState, librarrResults.length, librarrSearchError || librarrQueryError)}
        <div
          in:fade={{ duration: motionDuration(160) }}
          class="grid min-h-48 place-items-center text-center text-sm text-surface-700-300"
        >
          <div class="min-w-0 max-w-full">
            <BookOpen size={24} class="mx-auto mb-3 text-primary-500" />
            <p class="text-reflow">No {librarrSearchedMediaType} results found.</p>
            <p class="text-reflow mt-1">Try a title, author, or a shorter search.</p>
            {#if librarrWaitlistAllowed && book}
              <form
                method="POST"
                action="?/importLibrar"
                aria-describedby={librarrWaitlistError ? "librarr-waitlist-error" : undefined}
                class="mt-4 flex min-w-0 max-w-full justify-center"
                {@attach enhance(buildWaitlistSubmit(book.id))}
              >
                <ProfileField {profileId} {view} />
                <input type="hidden" name="id" value={book.id} />
                {#if getRunId(book.id)}<input type="hidden" name="run_id" value={getRunId(book.id)} />{/if}
                <input type="hidden" name="media_type" value={librarrMediaType} />
                <button
                  type="submit"
                  data-librarr-waitlist-submit
                  class="btn btn-sm btn-reflow min-h-11 preset-filled-primary-500"
                  aria-label={`Add ${waitlistFormatLabel} to waitlist: ${book.title} by ${book.author}`}
                  aria-disabled={waitlistDisabled}
                  aria-busy={waitlistPending}
                  >{#if waitlistPending}<RefreshCw
                      size={15}
                      class="animate-spin"
                    />{:else}<Library size={15} />{/if} Add {waitlistFormatLabel} to waitlist</button
                >
              </form>
            {/if}
          </div>
        </div>
      {/if}
      {#if librarrResults.length}
        {#if allHighConfidenceLibrarrResults.length > 1 && highConfidenceLibrarrResults.length > 0}<div class="mt-5 flex flex-wrap items-center justify-between gap-3 preset-tonal-primary p-3 text-sm rounded-container"><span><strong>{highConfidenceLibrarrResults.length} high-confidence {highConfidenceLibrarrResults.length === 1 ? "match" : "matches"}</strong><span class="ml-1 text-surface-700-300">(Librarr score ≥ 90)</span></span><button type="button" class="btn btn-sm btn-reflow min-h-11 preset-filled-primary-500" aria-label="Add high-confidence matches to Librarr" onclick={() => void addHighConfidenceLibrarrResults()} aria-disabled={waitlistDisabled || librarrAddingKey !== null || librarrBulkAdding} aria-busy={librarrBulkAdding}>{#if librarrBulkAdding}<RefreshCw size={14} class="animate-spin" /> Adding…{:else}<Library size={14} /> Add high-confidence matches{/if}</button></div>{/if}
        {#if librarrWaitlistAllowed && book}<div
            class="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-container bg-surface-500/10 p-3 text-sm"
          >
            <span class="text-reflow text-surface-700-300"
              >Don’t see the right {waitlistFormatLabel} edition?</span
            >
            <form
              method="POST"
              action="?/importLibrar"
              aria-describedby={librarrWaitlistError ? "librarr-waitlist-error" : undefined}
              class="min-w-0 max-w-full"
              {@attach enhance(buildWaitlistSubmit(book.id))}
            >
              <ProfileField {profileId} {view} />
              <input type="hidden" name="id" value={book.id} />
              {#if getRunId(book.id)}<input type="hidden" name="run_id" value={getRunId(book.id)} />{/if}
              <input type="hidden" name="media_type" value={librarrMediaType} />
              <button
                type="submit"
                data-librarr-waitlist-submit
                class="btn btn-sm btn-reflow min-h-11 preset-tonal-primary"
                aria-label={`Add ${waitlistFormatLabel} to waitlist: ${book.title} by ${book.author}`}
                aria-disabled={waitlistDisabled}
                aria-busy={waitlistPending}
                >{#if waitlistPending}<RefreshCw
                    size={15}
                    class="animate-spin"
                  />{:else}<Library size={15} />{/if} Add {waitlistFormatLabel} to waitlist</button
              >
            </form>
          </div>{/if}
        <div class="mt-5 space-y-3">
          {#each librarrResults as result, index (resultKey(result, index))}
            {const cover = $derived(resultCover(result))}
            <article
              in:fly={{
                y: 10,
                duration: motionDuration(220),
                delay: motionDelay(index, 24),
              }}
              class="flex min-w-0 flex-wrap items-center gap-3 preset-tonal-surface p-3 sm:gap-4 sm:p-4"
            >
              <div
                class="relative grid h-18 w-12 aspect-[2/3] shrink-0 place-items-center overflow-hidden rounded-lg preset-filled-surface-500"
              >
                <BookOpen
                  size={22}
                  class="text-surface-700-300"
                  aria-hidden="true"
                />
                {#if cover}<img
                    in:fade={{ duration: motionDuration(180) }}
                    class="absolute inset-0 h-full w-full object-cover"
                    src={cover}
                    alt={`Cover of ${resultTitle(result)}`}
                    width="48"
                    height="72"
                    loading="lazy"
                    onerror={(event) =>
                      ((event.currentTarget as HTMLImageElement).hidden =
                        true)}
                  />{/if}
              </div>
              <div class="min-w-0 flex-1 basis-[8rem]">
                <div class="flex flex-wrap items-center gap-2">
                  <h3
                    class="text-reflow text-base font-semibold text-surface-950-50 sm:text-lg"
                  >
                    {resultTitle(result)}
                  </h3>
                  {#if isResultRequested(result)}
                    <span
                      data-librarr-requested-badge
                      class="badge preset-tonal-secondary text-xs font-medium"
                    >Requested</span>
                  {/if}
                </div>
                <p class="text-reflow mt-1 text-sm text-surface-700-300">
                  {resultAuthor(result)}
                </p>
                <span
                  class="mt-1 block text-xs capitalize text-surface-700-300"
                  >{resultFormat(result)}</span
                >
                {#if resultScore(result) !== null}<span class="mt-1 block text-xs text-primary-700-300">Librarr match {resultScore(result)}/100</span>{/if}
              </div>
              <button
                type="button"
                data-librarr-result-action
                class="btn btn-sm ml-auto min-h-11 min-w-11 shrink-0 preset-tonal-secondary"
                aria-label={isResultRequested(result)
                  ? `Requested ${resultTitle(result)} in Librarr`
                  : `Add ${resultTitle(result)} to Librarr`}
                aria-disabled={waitlistDisabled || isResultRequested(result)}
                aria-busy={librarrAddingKey === resultIdentity(result)}
                onclick={() => void addLibrarrResult(result, index)}
                >{#if librarrAddingKey === resultIdentity(result)}<RefreshCw
                    size={15}
                    class="animate-spin"
                  />{:else if isResultRequested(result)}<Check
                    size={15}
                  />{:else}<Library size={15} />{/if}<span
                  class="hidden sm:inline"
                  >{isResultRequested(result) ? "Requested" : "Add"}</span
                ></button
              >
            </article>
          {/each}
        </div>
      {/if}
    </div>
  </ModalDialog>
{/if}
