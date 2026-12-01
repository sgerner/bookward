import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { parse } from "svelte/compiler";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  mergeDiscoverPaginationSlice,
  overlayDigestRunIds,
  reconcileDiscoverWorkspaceReload,
  replaceRecommendedWorkspaceBooks,
  resolveLibrarrDownloadReconciliation,
  type ReconcilableBook,
} from "./discover-reconciliation.js";
import {
  applyBookStatusDeltas,
  type BookStatusDelta,
  type WorkspaceBookSlices,
} from "./page-state.js";
import {
  createMarkReadSubmit,
  createPendingActionSubmit,
  createUndoDecisionSubmit,
  type ActionResultLike,
  type OptimisticChange,
} from "./reader-form-actions.js";
import { actions, load } from "../routes/+page.server.js";
import { GET as getRecommendationsPage } from "../routes/api/recommendations/+server.js";

type TestBook = ReconcilableBook & {
  title: string;
  author: string;
};

function makeRawEngineBook(
  id: number,
  status = "recommended",
  runId?: string,
): Record<string, unknown> {
  return {
    id,
    title: `Book ${id}`,
    author: `Author ${id}`,
    description: `Synopsis ${id}`,
    cover_url: `https://covers.example/${id}.jpg`,
    source_url: `https://books.example/${id}`,
    source_id: 1,
    release_date: "2026-11-15",
    date_kind: "day",
    genres: ["Science Fiction"],
    score: 95 - (id % 20),
    metadata_confidence: 0.9,
    explanation: ["Matches rated books"],
    status,
    normalized_key: `book-${id}::author-${id}`,
    created_at: "2026-10-01 00:00:00",
    updated_at: "2026-10-02 00:00:00",
    isbn13: String(9780000000000 + id),
    isbn10: String(1000000000 + id).slice(0, 10),
    score_batch_id: "batch-1",
    source_name: "Built-in",
    quality_work_id: `/works/OL${id}W`,
    quality_provider: "openlibrary",
    quality_isbn13: String(9780000000000 + id),
    quality_isbn10: String(1000000000 + id).slice(0, 10),
    ...(runId ? { recommendation_run_id: runId } : {}),
  };
}

function collectActionForms(
  node: unknown,
): Array<{ action: string; start: number; end: number }> {
  if (!node || typeof node !== "object") return [];
  const record = node as Record<string, unknown>;
  const found: Array<{ action: string; start: number; end: number }> = [];

  if (record.type === "RegularElement" && record.name === "form") {
    const attributes = record.attributes as Array<{
      type: string;
      name?: string;
      value?: Array<{ data?: string }>;
    }>;
    const actionAttr = attributes.find(
      (attr) => attr.type === "Attribute" && attr.name === "action",
    );
    const action =
      actionAttr?.value?.map((part) => part.data ?? "").join("") ?? "";
    if (action) {
      found.push({
        action,
        start: record.start as number,
        end: record.end as number,
      });
    }
  }

  for (const value of Object.values(record)) {
    if (Array.isArray(value)) {
      for (const child of value) found.push(...collectActionForms(child));
    } else if (value && typeof value === "object") {
      found.push(...collectActionForms(value));
    }
  }
  return found;
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("discover reconciliation helpers", () => {
  it("replaces recommended workspace books while keeping saved/imported items and overlays fresh digest run IDs", () => {
    const workspaceBooks: TestBook[] = [
      { id: 1, title: "Old Rec", author: "Author 1", status: "recommended", recommendation_run_id: "run-old" },
      { id: 2, title: "Saved Book", author: "Author 2", status: "saved" },
      { id: 3, title: "Imported Book", author: "Author 3", status: "imported" },
    ];
    const freshRecommended: TestBook[] = [
      { id: 10, title: "Fresh 10", author: "Author 10", status: "recommended", recommendation_run_id: "run-new" },
      { id: 11, title: "Fresh 11", author: "Author 11", status: "recommended", recommendation_run_id: "run-new" },
    ];

    const replaced = replaceRecommendedWorkspaceBooks(workspaceBooks, freshRecommended);
    expect(replaced.map((book) => [book.id, book.status])).toEqual([
      [10, "recommended"],
      [11, "recommended"],
      [2, "saved"],
      [3, "imported"],
    ]);

    const digestBooks: TestBook[] = [
      { id: 10, title: "Fresh 10", author: "Author 10", status: "recommended" },
      { id: 99, title: "Pinned Digest Only", author: "Author 99", status: "recommended", recommendation_run_id: "run-digest" },
    ];
    const overlaid = overlayDigestRunIds(digestBooks, replaced);
    expect(overlaid).toEqual([
      { id: 10, title: "Fresh 10", author: "Author 10", status: "recommended", recommendation_run_id: "run-new" },
      { id: 99, title: "Pinned Digest Only", author: "Author 99", status: "recommended", recommendation_run_id: "run-digest" },
    ]);
  });

  it("clears transient overrides on track_run=false reloads so server truth wins while keeping active Discover slices and monotonic offset", () => {
    const initialBooks: TestBook[] = [
      { id: 1, title: "Book 1", author: "Author 1", status: "saved" },
      { id: 2, title: "Book 2", author: "Author 2", status: "recommended", recommendation_run_id: "run-1" },
      { id: 3, title: "Book 3", author: "Author 3", status: "read", recommendation_run_id: "run-1" },
      { id: 99, title: "Book 99", author: "Author 99", status: "saved" },
    ];
    const paginatedSlice: TestBook[] = [
      { id: 25, title: "Book 25", author: "Author 25", status: "recommended", recommendation_run_id: "run-1" },
      { id: 26, title: "Book 26", author: "Author 26", status: "read", recommendation_run_id: "run-1" },
      { id: 27, title: "Book 27", author: "Author 27", status: "recommended", recommendation_run_id: "run-1" },
    ];

    const nextServerBooks: TestBook[] = [
      { id: 1, title: "Book 1", author: "Author 1", status: "saved" },
      { id: 99, title: "Book 99", author: "Author 99", status: "imported" },
      { id: 2, title: "Book 2", author: "Author 2", status: "recommended" },
    ];
    const nextServerDecisions: TestBook[] = [
      { id: 27, title: "Book 27", author: "Author 27", status: "rejected" },
    ];

    const reconciled = reconcileDiscoverWorkspaceReload({
      previousBooksSnapshot: initialBooks,
      priorRunId: "run-1",
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: true,
      workspaceBooks: initialBooks,
      additionalDiscoverBooks: paginatedSlice,
      bookStatusOverrides: { 99: "saved" },
      unfilteredDiscoverOffset: 32,
      unfilteredDiscoverHasMore: true,
      nextBooks: nextServerBooks,
      nextDecisions: nextServerDecisions,
      nextRunId: "",
      nextRecommendationsHasMore: true,
    });

    expect(reconciled).not.toBeNull();
    expect(reconciled!.bookStatusOverrides).toEqual({});
    expect(reconciled!.activeRunIdOverride).toBe("run-1");
    expect(reconciled!.discoverSessionInitializedOverride).toBe(true);
    expect(reconciled!.unfilteredDiscoverOffset).toBe(32);
    expect(reconciled!.unfilteredDiscoverHasMore).toBe(true);
    // Book 2 stays recommended with its run-1 attribution; books 1 and 99 reflect server truth;
    // locally-read books (3, 26) and server-decided book (27) are stripped from Discover slices.
    expect(
      reconciled!.workspaceBooks.map((b) => [b.id, b.status, b.recommendation_run_id]),
    ).toEqual([
      [2, "recommended", "run-1"],
      [1, "saved", undefined],
      [99, "imported", undefined],
    ]);
    expect(reconciled!.additionalDiscoverBooks.map((b) => b.id)).toEqual([25]);
  });

  it("adopts newly scanned recommended books and resets empty Discover session on cold-start track_run=false reloads", () => {
    const scannedBooks: TestBook[] = [
      { id: 10, title: "Scanned 1", author: "Author 1", status: "recommended" },
      { id: 11, title: "Scanned 2", author: "Author 2", status: "recommended" },
    ];

    const fromEmptyRun = reconcileDiscoverWorkspaceReload({
      previousBooksSnapshot: [],
      priorRunId: "run-empty",
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: true,
      workspaceBooks: [],
      additionalDiscoverBooks: [],
      bookStatusOverrides: {},
      unfilteredDiscoverOffset: 0,
      unfilteredDiscoverHasMore: false,
      nextBooks: scannedBooks,
      nextDecisions: [],
      nextRunId: "",
      nextRecommendationsHasMore: true,
    });
    expect(fromEmptyRun).toEqual({
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: false,
      workspaceBooks: scannedBooks,
      additionalDiscoverBooks: [],
      bookStatusOverrides: {},
      unfilteredDiscoverOffset: 2,
      unfilteredDiscoverHasMore: true,
    });

    // When unfilteredDiscoverOffset > 0 (user triaged all loaded cards), keep active session empty instead of resetting.
    const afterFullTriage = reconcileDiscoverWorkspaceReload({
      previousBooksSnapshot: scannedBooks,
      priorRunId: "run-active",
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: true,
      workspaceBooks: [{ id: 10, title: "Scanned 1", author: "Author 1", status: "saved" }],
      additionalDiscoverBooks: [],
      bookStatusOverrides: {},
      unfilteredDiscoverOffset: 24,
      unfilteredDiscoverHasMore: true,
      nextBooks: scannedBooks,
      nextDecisions: [],
      nextRunId: "",
      nextRecommendationsHasMore: true,
    });
    expect(afterFullTriage!.activeRunIdOverride).toBe("run-active");
    expect(afterFullTriage!.discoverSessionInitializedOverride).toBe(true);
    expect(afterFullTriage!.workspaceBooks).toEqual([]);
    expect(afterFullTriage!.unfilteredDiscoverOffset).toBe(24);
  });

  it("handles initial mount, off-Discover track_run=false reloads, and fresh SSR Discover runs cleanly", () => {
    const sampleBook: TestBook = {
      id: 1,
      title: "Book 1",
      author: "Author 1",
      status: "recommended",
      recommendation_run_id: "run-fresh",
    };

    expect(
      reconcileDiscoverWorkspaceReload({
        previousBooksSnapshot: null,
        priorRunId: "",
        activeRunIdOverride: null,
        discoverSessionInitializedOverride: false,
        workspaceBooks: [],
        additionalDiscoverBooks: [],
        bookStatusOverrides: {},
        unfilteredDiscoverOffset: 0,
        unfilteredDiscoverHasMore: false,
        nextBooks: [sampleBook],
        nextDecisions: [],
        nextRunId: "run-fresh",
        nextRecommendationsHasMore: true,
      }),
    ).toBeNull();

    const offDiscoverReload = reconcileDiscoverWorkspaceReload({
      previousBooksSnapshot: [],
      priorRunId: "",
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: false,
      workspaceBooks: [],
      additionalDiscoverBooks: [sampleBook],
      bookStatusOverrides: { 1: "saved" },
      unfilteredDiscoverOffset: 0,
      unfilteredDiscoverHasMore: false,
      nextBooks: [{ ...sampleBook, recommendation_run_id: undefined }],
      nextDecisions: [],
      nextRunId: "",
      nextRecommendationsHasMore: false,
    });
    expect(offDiscoverReload).toEqual({
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: false,
      workspaceBooks: [{ ...sampleBook, recommendation_run_id: undefined }],
      additionalDiscoverBooks: [],
      bookStatusOverrides: {},
      unfilteredDiscoverOffset: 1,
      unfilteredDiscoverHasMore: false,
    });

    const freshRunReload = reconcileDiscoverWorkspaceReload({
      previousBooksSnapshot: [],
      priorRunId: "run-old",
      activeRunIdOverride: "run-old",
      discoverSessionInitializedOverride: true,
      workspaceBooks: [],
      additionalDiscoverBooks: [{ ...sampleBook, id: 25 }],
      bookStatusOverrides: { 1: "saved" },
      unfilteredDiscoverOffset: 32,
      unfilteredDiscoverHasMore: false,
      nextBooks: [sampleBook],
      nextDecisions: [],
      nextRunId: "run-fresh",
      nextRecommendationsHasMore: true,
    });
    expect(freshRunReload).toEqual({
      activeRunIdOverride: null,
      discoverSessionInitializedOverride: true,
      workspaceBooks: [sampleBook],
      additionalDiscoverBooks: [],
      bookStatusOverrides: {},
      unfilteredDiscoverOffset: 1,
      unfilteredDiscoverHasMore: true,
      discoverLoadError: "",
    });
  });

  it("never hard-codes imported on Librarr downloads and invalidates only when candidate status is absent", () => {
    expect(
      resolveLibrarrDownloadReconciliation({
        candidate: { id: 10, status: "imported" },
      }),
    ).toEqual({
      candidateId: 10,
      candidateStatus: "imported",
      shouldInvalidate: false,
    });

    expect(
      resolveLibrarrDownloadReconciliation({
        candidate: { id: 10, status: "saved" },
      }),
    ).toEqual({
      candidateId: 10,
      candidateStatus: "saved",
      shouldInvalidate: false,
    });

    expect(
      resolveLibrarrDownloadReconciliation({
        candidate: { id: 10, status: "read" },
      }),
    ).toEqual({
      candidateId: 10,
      candidateStatus: "read",
      shouldInvalidate: false,
    });

    expect(resolveLibrarrDownloadReconciliation({})).toEqual({
      candidateId: undefined,
      candidateStatus: undefined,
      shouldInvalidate: true,
    });
  });

  it("merges paginated Discover slices without duplicating items, advances offset monotonically, and initializes lazy runs", () => {
    const existing: TestBook[] = [
      { id: 1, title: "Book 1", author: "Author 1", status: "saved", recommendation_run_id: "run-1" },
      { id: 2, title: "Book 2", author: "Author 2", status: "recommended", recommendation_run_id: "run-1" },
    ];
    const incoming: TestBook[] = [
      { id: 2, title: "Book 2", author: "Author 2", status: "recommended", recommendation_run_id: "run-1" },
      { id: 25, title: "Book 25", author: "Author 25", status: "recommended", recommendation_run_id: "run-1" },
      { id: 26, title: "Book 26", author: "Author 26", status: "recommended", recommendation_run_id: "run-1" },
    ];

    const merged = mergeDiscoverPaginationSlice({
      existingBooks: existing,
      additionalDiscoverBooks: [],
      incomingItems: incoming,
      hasMore: true,
      responseRunId: "run-1",
      activeRunId: "",
      unfilteredDiscoverOffset: 24,
      discoverVisibleCount: 24,
      priorFilteredCount: 23,
      pageSize: 8,
    });

    expect(merged.additionalDiscoverBooks.map((b) => b.id)).toEqual([25, 26]);
    expect(merged.unfilteredDiscoverOffset).toBe(27);
    expect(merged.unfilteredDiscoverHasMore).toBe(true);
    expect(merged.discoverVisibleCount).toBe(32);
    expect(merged.activeRunIdOverride).toBe("run-1");
    expect(merged.discoverSessionInitializedOverride).toBe(true);
  });

  it("awaits advisory flushTelemetry in reader-form-actions submit enhancers without invalidating workspace data", async () => {
    const lifecycleOrder: string[] = [];
    const submit = createPendingActionSubmit({
      key: "save-5",
      setPending: () => undefined,
      announceError: () => undefined,
      onBeforeOptimistic: () => {
        lifecycleOrder.push("beforeOptimistic");
      },
      startOptimistic: () => {
        lifecycleOrder.push("startOptimistic");
        return {
          commit: () => lifecycleOrder.push("commit"),
        };
      },
      onAfterOptimistic: () => {
        lifecycleOrder.push("afterOptimistic");
      },
      flushTelemetry: async () => {
        lifecycleOrder.push("flushTelemetry");
        throw new Error("Advisory telemetry failure");
      },
      onSuccess: () => {
        lifecycleOrder.push("onSuccess");
      },
    });

    const handleResult = await submit({
      action: new URL("http://afterword.test/?/decide"),
      formData: new FormData(),
      formElement: undefined,
      submitter: null,
    } as never);
    const update = vi.fn().mockResolvedValue(undefined);
    await handleResult!({
      update,
      result: {
        type: "success",
        status: 200,
        data: { delta: { books: [{ id: 5, status: "saved" }] } },
      },
    } as never);

    expect(update).toHaveBeenCalledWith({
      reset: false,
      navigate: false,
      invalidateAll: false,
    });
    expect(lifecycleOrder).toEqual([
      "beforeOptimistic",
      "startOptimistic",
      "afterOptimistic",
      "flushTelemetry",
      "onSuccess",
      "commit",
    ]);

    const undoFlushed = vi.fn().mockResolvedValue(undefined);
    const undoSubmit = createUndoDecisionSubmit({
      key: "undo-5",
      setPending: () => undefined,
      startOptimistic: () => undefined,
      clearUndoKey: () => undefined,
      announceError: () => undefined,
      flushTelemetry: undoFlushed,
    });
    const undoHandle = await undoSubmit({
      formData: new FormData(),
      submitter: null,
    } as never);
    const undoUpdate = vi.fn().mockResolvedValue(undefined);
    await undoHandle!({
      update: undoUpdate,
      result: { type: "success", status: 200, data: {} },
    } as never);
    expect(undoFlushed).toHaveBeenCalledTimes(1);
    expect(undoUpdate).toHaveBeenCalledWith({
      reset: false,
      navigate: false,
      invalidateAll: false,
    });

    const readFlushed = vi.fn().mockResolvedValue(undefined);
    const markReadSubmit = createMarkReadSubmit({
      bookId: 5,
      setError: () => undefined,
      setPending: () => undefined,
      startOptimistic: () => undefined,
      onSuccess: () => undefined,
      flushTelemetry: readFlushed,
    });
    const readHandle = await markReadSubmit({
      formData: new FormData(),
      submitter: null,
    } as never);
    const readUpdate = vi.fn().mockResolvedValue(undefined);
    await readHandle!({
      update: readUpdate,
      result: { type: "success", status: 200, data: {} },
    } as never);
    expect(readFlushed).toHaveBeenCalledTimes(1);
    expect(readUpdate).toHaveBeenCalledWith({
      reset: false,
      navigate: false,
      invalidateAll: false,
    });
  });
});

describe("+page.svelte UI form wiring & multi-click Discover session flow", () => {
  it("wires decide, undoDecision, markRead, shortlistBulk, and importLibrar forms in +page.svelte onto non-invalidating delta enhancers", () => {
    const source = readFileSync(
      fileURLToPath(new URL("../routes/+page.svelte", import.meta.url)),
      "utf8",
    );
    const ast = parse(source, { modern: true });
    const forms = collectActionForms(ast.fragment);

    const expectedEnhancers: Record<string, string[]> = {
      "?/decide": ["use:enhance={setPending("],
      "?/undoDecision": ["use:enhance={submitUndoDecision("],
      "?/markRead": ["use:enhance={submitMarkRead("],
      "?/shortlistBulk": ["use:enhance={setPendingDigestBulk()"],
      "?/importLibrar": ["use:enhance={setPending("],
    };

    let matchedFormCount = 0;
    for (const [actionName, allowedSnippets] of Object.entries(expectedEnhancers)) {
      const actionForms = forms.filter((form) => form.action === actionName);
      expect(actionForms.length, `Expected at least one ${actionName} form`).toBeGreaterThan(0);
      matchedFormCount += actionForms.length;
      for (const form of actionForms) {
        const snippet = source.slice(form.start, form.end);
        expect(
          allowedSnippets.some((expected) => snippet.includes(expected)),
          `Expected ${actionName} form to use ${allowedSnippets.join(" or ")}:\n${snippet.slice(0, 220)}`,
        ).toBe(true);
      }
    }
    expect(matchedFormCount).toBeGreaterThanOrEqual(9);

    const importForms = forms.filter((form) => form.action === "?/importLibrar");
    expect(importForms.length).toBe(1);
    expect(source.slice(importForms[0].start, importForms[0].end)).toContain(
      'name="run_id"',
    );

    expect(source).toContain("flushTelemetry: () => telemetry.flush()");
    expect(source).toContain("startOrRefreshDiscoverRun(true)");
    expect(source).not.toContain('optimisticBookStatus(id, "imported")');
  });

  it("executes a 5-click Discover triage + pagination + undo + Shortlist Librarr import + shallow-routed reload flow within 1 recommendation run", async () => {
    const catalog = new Map<number, { status: string; priorStatus: string }>();
    for (let id = 1; id <= 32; id++) {
      catalog.set(id, { status: "recommended", priorStatus: "recommended" });
    }

    let overviewRunCreations = 0;
    let loadCalls = 0;
    let nextDecisionId = 100;
    const decisionsById = new Map<number, { bookId: number; previousStatus: string }>();
    const recordedDecisionBodies: Array<{ id: number; body: Record<string, unknown> }> = [];
    const recordedImportBodies: Array<{ id: number; body: Record<string, unknown> }> = [];
    const paginatedRunRequests: string[] = [];

    const baseSettings = {
      embedding_backend: "local",
      embedding_model: "hashing-768",
      embedding_url: "",
      embedding_api_key_set: false,
      librarr_url: "http://librarr.local",
      librarr_api_key_set: true,
      librarr_media_type: "ebook",
      digest: {},
      api_tokens: [],
    };

    const fetchMock = vi.fn().mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(typeof input === "string" ? input : input.toString());

      if (url.pathname === "/api/overview") {
        const trackRun = url.searchParams.get("track_run") !== "false";
        const runId = trackRun ? `run-session-${++overviewRunCreations}` : undefined;
        const recommendedIds = [...catalog.entries()]
          .filter(([, entry]) => entry.status === "recommended")
          .map(([id]) => id)
          .slice(0, 24);
        const nonRecommendedIds = [...catalog.entries()]
          .filter(([, entry]) =>
            ["saved", "imported"].includes(entry.status),
          )
          .map(([id]) => id);
        const decisionIds = [...catalog.entries()]
          .filter(([, entry]) =>
            ["rejected", "maybe_later"].includes(entry.status),
          )
          .map(([id]) => id);

        return Response.json({
          ...(runId ? { recommendation_run_id: runId } : {}),
          recommendations_has_more: true,
          recommendations: [
            ...recommendedIds.map((id) =>
              makeRawEngineBook(id, "recommended", runId),
            ),
            ...nonRecommendedIds.map((id) =>
              makeRawEngineBook(id, catalog.get(id)!.status),
            ),
          ],
          decisions: decisionIds.map((id) =>
            makeRawEngineBook(id, catalog.get(id)!.status),
          ),
          decisions_has_more: false,
          history: [],
          sources: [],
          settings: baseSettings,
        });
      }

      if (url.pathname === "/api/recommendations") {
        const runId = url.searchParams.get("run_id") ?? "";
        const offset = Number(url.searchParams.get("offset") ?? "0");
        const limit = Number(url.searchParams.get("limit") ?? "9");
        paginatedRunRequests.push(`${runId}:${offset}:${limit}`);
        const recommendedIds = [...catalog.entries()]
          .filter(([, entry]) => entry.status === "recommended")
          .map(([id]) => id)
          .slice(offset, offset + limit);
        return Response.json(
          recommendedIds.map((id) => makeRawEngineBook(id, "recommended", runId)),
        );
      }

      const feedbackMatch = url.pathname.match(/^\/api\/recommendations\/(\d+)\/feedback$/);
      if (feedbackMatch) {
        const id = Number(feedbackMatch[1]);
        const body = JSON.parse(String(init?.body ?? "{}")) as {
          action: string;
          run_id?: string;
        };
        recordedDecisionBodies.push({ id, body });
        const previousStatus = catalog.get(id)?.status ?? "recommended";
        const nextStatus =
          body.action === "save"
            ? "saved"
            : body.action === "reject"
              ? "rejected"
              : body.action === "maybe_later"
                ? "maybe_later"
                : "recommended";
        catalog.set(id, { status: nextStatus, priorStatus: previousStatus });
        const decisionId = ++nextDecisionId;
        decisionsById.set(decisionId, { bookId: id, previousStatus });
        return Response.json({
          id,
          status: nextStatus,
          decision_id: decisionId,
        });
      }

      const undoMatch = url.pathname.match(/^\/api\/recommendations\/(\d+)\/undo$/);
      if (undoMatch) {
        const id = Number(undoMatch[1]);
        const body = JSON.parse(String(init?.body ?? "{}")) as { decision_id: number };
        const record = decisionsById.get(body.decision_id);
        const restoredStatus = record?.previousStatus ?? "recommended";
        catalog.set(id, { status: restoredStatus, priorStatus: restoredStatus });
        return Response.json({ id, status: restoredStatus });
      }

      const importMatch = url.pathname.match(/^\/api\/recommendations\/(\d+)\/import$/);
      if (importMatch) {
        const id = Number(importMatch[1]);
        const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : {};
        recordedImportBodies.push({ id, body });
        const currentStatus = catalog.get(id)?.status ?? "saved";
        const nextStatus = currentStatus === "read" ? "read" : "imported";
        catalog.set(id, { status: nextStatus, priorStatus: currentStatus });
        return Response.json({ id, status: nextStatus });
      }

      throw new Error(`Unexpected fetch URL: ${url.toString()}`);
    });
    vi.stubGlobal("fetch", fetchMock);

    // Harness mirroring +page.svelte workspace state + SvelteKit's enhance update() behavior
    let currentViewUrl = new URL("http://afterword.test/");
    let serverData = (await load({
      url: currentViewUrl,
      locals: { user: null },
    } as never)) as {
      recommendation_run_id: string;
      books: TestBook[];
      decisions: TestBook[];
      recommendations_has_more: boolean;
    };
    loadCalls += 1;

    let activeRunIdOverride: string | null = null;
    let discoverSessionInitializedOverride = Boolean(serverData.recommendation_run_id);
    let workspaceBooks: TestBook[] = [...serverData.books];
    let workspaceDecisions: TestBook[] = [...serverData.decisions];
    let additionalDiscoverBooks: TestBook[] = [];
    let additionalDecisionBooks: TestBook[] = [];
    let detachedBooks = new Map<number, TestBook>();
    let bookStatusOverrides: Record<number, string> = {};
    const undoSnapshots = new Map<number, TestBook>();
    let unfilteredDiscoverOffset = serverData.books.filter(
      (b) => b.status === "recommended",
    ).length;
    let unfilteredDiscoverHasMore = Boolean(serverData.recommendations_has_more);
    let discoverVisibleCount = 8;
    let previousBooksSnapshot: TestBook[] | null = serverData.books;
    let priorRunId = serverData.recommendation_run_id;

    const getActiveRunId = () =>
      activeRunIdOverride ?? serverData.recommendation_run_id;

    const getAllBooks = (): TestBook[] => {
      const byId = new Map<number, TestBook>();
      for (const raw of [
        ...workspaceBooks,
        ...workspaceDecisions,
        ...additionalDiscoverBooks,
        ...additionalDecisionBooks,
        ...detachedBooks.values(),
      ]) {
        if (!byId.has(raw.id)) {
          const override = bookStatusOverrides[raw.id];
          byId.set(raw.id, override === undefined ? raw : { ...raw, status: override });
        }
      }
      return [...byId.values()];
    };

    const commitStatusDeltas = (updates: readonly BookStatusDelta[]) => {
      const slices: WorkspaceBookSlices<TestBook> = {
        serverBooks: workspaceBooks,
        serverDecisions: workspaceDecisions,
        digestReviewBooks: [],
        additionalDiscoverBooks,
        additionalDecisionBooks,
        filteredDiscoverBooks: [],
        queriedDecisionBooks: [],
        detachedBooks,
      };
      const applied = applyBookStatusDeltas(slices, updates, {
        fallbackSnapshots: undoSnapshots,
      });
      workspaceBooks = applied.serverBooks;
      workspaceDecisions = applied.serverDecisions;
      additionalDiscoverBooks = applied.additionalDiscoverBooks;
      additionalDecisionBooks = applied.additionalDecisionBooks;
      detachedBooks = applied.detachedBooks;
      unfilteredDiscoverOffset = getActiveRunId()
        ? Math.max(unfilteredDiscoverOffset, applied.unfilteredDiscoverOffset)
        : applied.unfilteredDiscoverOffset;
      const cleaned = { ...bookStatusOverrides };
      for (const item of updates) {
        delete cleaned[item.id];
      }
      bookStatusOverrides = cleaned;
    };

    const runReload = async (url: URL, isDataRequest = true) => {
      currentViewUrl = url;
      const nextData = (await load({
        url: currentViewUrl,
        isDataRequest,
        locals: { user: null },
      } as never)) as typeof serverData;
      loadCalls += 1;
      const reconciled = reconcileDiscoverWorkspaceReload({
        previousBooksSnapshot,
        priorRunId,
        activeRunIdOverride,
        discoverSessionInitializedOverride,
        workspaceBooks,
        additionalDiscoverBooks,
        bookStatusOverrides,
        unfilteredDiscoverOffset,
        unfilteredDiscoverHasMore,
        nextBooks: nextData.books,
        nextDecisions: nextData.decisions,
        nextRunId: nextData.recommendation_run_id,
        nextRecommendationsHasMore: Boolean(nextData.recommendations_has_more),
      });
      if (reconciled) {
        activeRunIdOverride = reconciled.activeRunIdOverride;
        discoverSessionInitializedOverride =
          reconciled.discoverSessionInitializedOverride;
        workspaceBooks = reconciled.workspaceBooks;
        additionalDiscoverBooks = reconciled.additionalDiscoverBooks;
        bookStatusOverrides = reconciled.bookStatusOverrides;
        unfilteredDiscoverOffset = reconciled.unfilteredDiscoverOffset;
        unfilteredDiscoverHasMore = reconciled.unfilteredDiscoverHasMore;
      }
      workspaceDecisions = [...nextData.decisions];
      serverData = nextData;
      previousBooksSnapshot = nextData.books;
      priorRunId = getActiveRunId();
    };

    const simulatePendingAction = async (params: {
      key: string;
      actionUrl: string;
      formData: FormData;
      startOptimistic?: (fd: FormData) => OptimisticChange | void;
      serverAction: (fd: FormData) => unknown;
    }) => {
      const submit = createPendingActionSubmit<{
        delta?: { books?: BookStatusDelta[] };
        undo_id?: number;
      }>({
        key: params.key,
        setPending: () => undefined,
        startOptimistic: params.startOptimistic,
        announceError: (msg) => {
          throw new Error(msg);
        },
        flushTelemetry: () => Promise.resolve(),
        onSuccess: ({ data: responseData, reloadedWorkspace }) => {
          if (!reloadedWorkspace && responseData?.delta?.books) {
            commitStatusDeltas(responseData.delta.books);
          }
        },
      });
      const complete = await submit({
        action: new URL(params.actionUrl),
        formData: params.formData,
        formElement: undefined,
        submitter: null,
      } as never);
      const rawOutput = (await Promise.resolve(
        params.serverAction(params.formData),
      )) as Record<string, unknown>;
      const result: ActionResultLike = {
        type: "success",
        status: 200,
        data: rawOutput,
      };
      await complete!({
        result,
        update: async (opts?: { invalidateAll?: boolean }) => {
          if (opts?.invalidateAll !== false) {
            await runReload(currentViewUrl);
          }
        },
      } as never);
      return rawOutput;
    };

    const optimisticDecision = (fd: FormData): OptimisticChange | void => {
      const id = Number(fd.get("id"));
      const nextStatus = String(fd.get("status") ?? "");
      const targetBook = getAllBooks().find((item) => item.id === id);
      if (!targetBook) return;
      undoSnapshots.set(id, { ...targetBook });
      const previousOverride = bookStatusOverrides[id];
      bookStatusOverrides = { ...bookStatusOverrides, [id]: nextStatus };
      return {
        commit: () => {
          const next = { ...bookStatusOverrides };
          delete next[id];
          bookStatusOverrides = next;
        },
        rollback: () => {
          const next = { ...bookStatusOverrides };
          if (previousOverride === undefined) delete next[id];
          else next[id] = previousOverride;
          bookStatusOverrides = next;
        },
      };
    };

    // Reveal initial 24 cards and paginate past 24 -> 32 cards on run-session-1
    discoverVisibleCount = 24;
    const pageResponse = await getRecommendationsPage({
      url: new URL(
        `http://afterword.test/api/recommendations?status=recommended&limit=8&offset=${unfilteredDiscoverOffset}&run_id=${getActiveRunId()}`,
      ),
    } as never);
    const pagePayload = (await pageResponse.json()) as {
      items: TestBook[];
      has_more: boolean;
      recommendation_run_id?: string;
    };
    const mergedSlice = mergeDiscoverPaginationSlice({
      existingBooks: getAllBooks(),
      additionalDiscoverBooks,
      incomingItems: pagePayload.items,
      hasMore: pagePayload.has_more,
      responseRunId: pagePayload.recommendation_run_id,
      activeRunId: getActiveRunId(),
      unfilteredDiscoverOffset,
      discoverVisibleCount,
      priorFilteredCount: 24,
      pageSize: 8,
    });
    additionalDiscoverBooks = mergedSlice.additionalDiscoverBooks;
    unfilteredDiscoverOffset = mergedSlice.unfilteredDiscoverOffset;
    unfilteredDiscoverHasMore = mergedSlice.unfilteredDiscoverHasMore;
    discoverVisibleCount = mergedSlice.discoverVisibleCount;
    expect(paginatedRunRequests).toEqual(["run-session-1:24:9"]);
    expect(unfilteredDiscoverOffset).toBe(32);

    // Perform 5 triage clicks across initial and paginated cards
    const fiveClicks: Array<[number, string]> = [
      [1, "saved"],
      [2, "rejected"],
      [3, "maybe_later"],
      [25, "saved"],
      [26, "rejected"],
    ];
    let lastDecisionOutput: Record<string, unknown> = {};
    for (const [bookId, status] of fiveClicks) {
      const fd = new FormData();
      fd.set("id", String(bookId));
      fd.set("status", status);
      fd.set("run_id", getActiveRunId());
      lastDecisionOutput = await simulatePendingAction({
        key: `decide-${bookId}`,
        actionUrl: "http://afterword.test/?/decide",
        formData: fd,
        startOptimistic: optimisticDecision,
        serverAction: (body) =>
          actions.decide!({
            request: new Request("http://afterword.test", {
              method: "POST",
              body,
            }),
          } as never),
      });
    }

    // All 5 triage clicks ran without re-running `load` or creating new runs, and kept monotonic offset 32!
    expect(overviewRunCreations).toBe(1);
    expect(loadCalls).toBe(1);
    expect(bookStatusOverrides).toEqual({});
    expect(unfilteredDiscoverOffset).toBe(32);
    expect(
      recordedDecisionBodies.every((entry) => entry.body.run_id === "run-session-1"),
    ).toBe(true);

    const remainingDiscoverIds = getAllBooks()
      .filter((b) => b.status === "recommended")
      .map((b) => b.id);
    expect(remainingDiscoverIds).toContain(27);
    expect(remainingDiscoverIds).toContain(32);
    expect(remainingDiscoverIds).not.toContain(1);
    expect(remainingDiscoverIds).not.toContain(25);
    expect(remainingDiscoverIds).not.toContain(26);

    // Undo the 5th click (book 26) via createUndoDecisionSubmit and verify server delta restores "recommended"
    const undoFd = new FormData();
    undoFd.set("id", "26");
    undoFd.set("decision_id", String(lastDecisionOutput.undo_id));
    const undoSubmit = createUndoDecisionSubmit<{
      delta?: { books?: BookStatusDelta[] };
    }>({
      key: `undo-${lastDecisionOutput.undo_id}`,
      setPending: () => undefined,
      startOptimistic: () => undefined,
      clearUndoKey: () => undefined,
      announceError: (msg) => {
        throw new Error(msg);
      },
      flushTelemetry: () => Promise.resolve(),
      onSuccess: (responseData) => {
        if (responseData?.delta?.books) {
          commitStatusDeltas(responseData.delta.books);
        }
      },
    });
    const undoHandle = await undoSubmit({
      formData: undoFd,
      submitter: null,
    } as never);
    const undoRaw = await actions.undoDecision!({
      request: new Request("http://afterword.test", {
        method: "POST",
        body: undoFd,
      }),
    } as never);
    await undoHandle!({
      result: { type: "success", status: 200, data: undoRaw },
      update: async (opts?: { invalidateAll?: boolean }) => {
        if (opts?.invalidateAll !== false) {
          await runReload(currentViewUrl);
        }
      },
    } as never);

    expect(overviewRunCreations).toBe(1);
    expect(loadCalls).toBe(1);
    expect(getAllBooks().find((b) => b.id === 26)?.status).toBe("recommended");

    // Submit `importLibrar` on book 1: runs locally via delta (`invalidateAll: false`), forwards run_id,
    // and adopts the server-returned status without re-running `load` or fabricating "imported" client-side.
    const importFd = new FormData();
    importFd.set("id", "1");
    importFd.set("run_id", "run-session-1");
    await simulatePendingAction({
      key: "import-1",
      actionUrl: "http://afterword.test/?/importLibrar",
      formData: importFd,
      serverAction: (body) =>
        actions.importLibrar!({
          request: new Request("http://afterword.test/?view=saved", {
            method: "POST",
            body,
          }),
        } as never),
    });

    expect(overviewRunCreations).toBe(1);
    expect(loadCalls).toBe(1);
    expect(recordedImportBodies).toEqual([{ id: 1, body: { run_id: "run-session-1" } }]);
    expect(getAllBooks().find((b) => b.id === 1)?.status).toBe("imported");

    // Verify an already-read candidate keeps server-returned "read" on importLibrar without fabricating "imported"
    catalog.set(25, { status: "read", priorStatus: "saved" });
    const importReadFd = new FormData();
    importReadFd.set("id", "25");
    importReadFd.set("run_id", "run-session-1");
    await simulatePendingAction({
      key: "import-25",
      actionUrl: "http://afterword.test/?/importLibrar",
      formData: importReadFd,
      serverAction: (body) =>
        actions.importLibrar!({
          request: new Request("http://afterword.test/?view=saved", {
            method: "POST",
            body,
          }),
        } as never),
    });
    expect(getAllBooks().find((b) => b.id === 25)?.status).toBe("read");

    // Finally, simulate a shallow-routed client invalidation (`isDataRequest: true` against `/`)
    // such as a fallback Librarr modal download without candidate status:
    await runReload(new URL("http://afterword.test/"), true);

    expect(overviewRunCreations).toBe(1);
    expect(loadCalls).toBe(2);
    expect(bookStatusOverrides).toEqual({});
    expect(getAllBooks().find((b) => b.id === 1)?.status).toBe("imported");
    expect(getActiveRunId()).toBe("run-session-1");
    expect(unfilteredDiscoverOffset).toBe(32);
    expect(
      getAllBooks()
        .filter((b) => b.status === "recommended")
        .map((b) => b.id),
    ).toContain(32);
  });
});
