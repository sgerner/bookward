import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("AuthorBacklistModal in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_author_modal_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_AuthorModalHost.svelte": `
          <script lang="ts">
            import AuthorBacklistModal from "./AuthorBacklistModal.svelte";
            import type { FollowedAuthor, MutedAuthor } from "#lib/muted-authors.js";
            import {
              applyBookStatusDeltas,
              computeShortlistTotalCount,
              reconcileUnknownBookDeltas,
              type BookStatusDelta,
              type HydratedOverviewSlices,
            } from "#lib/page-state.js";
            import { createPendingActionSubmit } from "#lib/reader-form-actions.js";
            import type { SetPendingFn } from "./types.js";

            let open = $state(false);
            let author = $state("Tamsyn Muir");
            let authorKey = $state<string | null>("tamsyn muir");
            let opener = $state<Element | null>(null);
            let followedAuthors = $state<FollowedAuthor[]>([]);
            let mutedAuthors = $state<MutedAuthor[]>([]);
            let filterTabCalls = $state<string[]>([]);
            let filterBucketCalls = $state<Array<{ target: string; author: string }>>([]);
            let announcedErrors = $state<string[]>([]);
            let pendingKeys = $state<Record<string, boolean>>({});
            let bookStatusOverrides = $state<Record<number, string>>({});
            let decisionCommitCount = $state(0);
            let decisionBeforeUpdateCount = $state(0);
            let decisionRollbackCount = $state(0);
            let hydratedSlices = $state<HydratedOverviewSlices>({
              discover: true,
              saved: false,
              decisions: true,
              history: false,
            });
            let workspaceShortlistCount = $state(1);

            const shortlistTotalCount = $derived(
              computeShortlistTotalCount({
                hydratedSaved: hydratedSlices.saved,
                serverShortlistCount: workspaceShortlistCount,
                baselineShortlistIds: new Set(),
                effectiveBooks: [],
              }),
            );

            function openModal(nextAuthor: string, nextKey: string | null, el: Element | null) {
              author = nextAuthor;
              authorKey = nextKey;
              opener = el;
              open = true;
            }

            function announceActionError(message: string) {
              announcedErrors = [...announcedErrors, message];
            }

            function isPending(key: string): boolean {
              return Boolean(pendingKeys[key]);
            }

            function withPending(key: string, next: boolean) {
              pendingKeys = { ...pendingKeys, [key]: next };
            }

            const setPending: SetPendingFn = (key, optimistic, options) =>
              createPendingActionSubmit<{ delta?: { books?: BookStatusDelta[] } }>({
                key,
                isPending,
                setPending: withPending,
                startOptimistic: optimistic,
                announceError: announceActionError,
                onError: options?.onError,
                onSuccess: ({ data }) => {
                  const updates = data?.delta?.books ?? [];
                  if (!updates.length) return;
                  const applied = applyBookStatusDeltas(
                    {
                      serverBooks: [],
                      serverShortlistBooks: [],
                      serverDecisions: [],
                      digestReviewBooks: [],
                      additionalDiscoverBooks: [],
                      additionalDecisionBooks: [],
                      filteredDiscoverBooks: [],
                      queriedDecisionBooks: [],
                      detachedBooks: new Map(),
                    },
                    updates,
                  );
                  const reconciled = reconcileUnknownBookDeltas({
                    unknownBookIds: applied.unknownBookIds,
                    updates,
                    previousStatuses: options?.previousBookStatuses,
                    hydratedSlices,
                    workspaceShortlistCount,
                    shortlistTotalCount,
                  });
                  if (reconciled.changed) {
                    hydratedSlices = reconciled.hydratedSlices;
                    workspaceShortlistCount = reconciled.workspaceShortlistCount;
                  }
                },
              });

            function optimisticFollowAuthor(authorName: string) {
              return () => {
                const previous = followedAuthors;
                followedAuthors = [
                  ...followedAuthors,
                  { key: authorName.toLowerCase(), name: authorName },
                ];
                return {
                  rollback() {
                    followedAuthors = previous;
                  },
                };
              };
            }

            function optimisticUnfollowAuthor(key: string) {
              return () => {
                const previous = followedAuthors;
                followedAuthors = followedAuthors.filter((entry) => entry.key !== key);
                return {
                  rollback() {
                    followedAuthors = previous;
                  },
                };
              };
            }

            function optimisticMuteAuthor(authorName: string) {
              return () => {
                const previous = mutedAuthors;
                mutedAuthors = [
                  ...mutedAuthors,
                  { key: authorName.toLowerCase(), name: authorName },
                ];
                return {
                  rollback() {
                    mutedAuthors = previous;
                  },
                };
              };
            }

            function optimisticUnmuteAuthor(key: string) {
              return () => {
                const previous = mutedAuthors;
                mutedAuthors = mutedAuthors.filter((entry) => entry.key !== key);
                return {
                  rollback() {
                    mutedAuthors = previous;
                  },
                };
              };
            }

            function optimisticDecision(formData: FormData) {
              const id = Number(formData.get("id"));
              const status = String(formData.get("status") ?? "");
              if (!Number.isInteger(id) || !status) return;
              const previous = bookStatusOverrides[id];
              bookStatusOverrides = { ...bookStatusOverrides, [id]: status };
              return {
                beforeUpdate() {
                  decisionBeforeUpdateCount += 1;
                },
                commit(result?: {
                  type?: string;
                  data?: { delta?: { books?: Array<{ id: number; status: string }> } };
                }) {
                  decisionCommitCount += 1;
                  if (bookStatusOverrides[id] !== status) return;
                  if (!Array.isArray(result?.data?.delta?.books)) return;
                  const next = { ...bookStatusOverrides };
                  if (previous === undefined) delete next[id];
                  else next[id] = previous;
                  bookStatusOverrides = next;
                },
                rollback() {
                  decisionRollbackCount += 1;
                  if (bookStatusOverrides[id] !== status) return;
                  const next = { ...bookStatusOverrides };
                  if (previous === undefined) delete next[id];
                  else next[id] = previous;
                  bookStatusOverrides = next;
                },
              };
            }

            const win = window as unknown as Record<string, unknown>;
            win.__openAuthor = (nextAuthor: string, nextKey: string | null) => {
              openModal(nextAuthor, nextKey, opener);
            };
            win.__setAuthorPrefs = (nextFollowed: FollowedAuthor[], nextMuted: MutedAuthor[]) => {
              followedAuthors = nextFollowed;
              mutedAuthors = nextMuted;
            };
            win.__resetWorkspaceState = (next?: {
              hydratedSlices?: HydratedOverviewSlices;
              workspaceShortlistCount?: number;
            }) => {
              hydratedSlices = next?.hydratedSlices ?? {
                discover: true,
                saved: false,
                decisions: true,
                history: false,
              };
              workspaceShortlistCount = next?.workspaceShortlistCount ?? 1;
              announcedErrors = [];
              bookStatusOverrides = {};
              decisionCommitCount = 0;
              decisionBeforeUpdateCount = 0;
              decisionRollbackCount = 0;
            };
            win.__getModalHostState = () => ({
              open,
              followedAuthors: [...followedAuthors],
              mutedAuthors: [...mutedAuthors],
              filterTabCalls: [...filterTabCalls],
              filterBucketCalls: [...filterBucketCalls],
              announcedErrors: [...announcedErrors],
              hydratedSlices: { ...hydratedSlices },
              workspaceShortlistCount,
              shortlistTotalCount,
              bookStatusOverrides: { ...bookStatusOverrides },
              decisionCommitCount,
              decisionBeforeUpdateCount,
              decisionRollbackCount,
            });
          </script>

          <main>
            <button
              type="button"
              id="opener-muir"
              onclick={(e) => openModal("Tamsyn Muir", "tamsyn muir", e.currentTarget)}
            >
              Tamsyn Muir
            </button>
            <button
              type="button"
              id="opener-empty"
              onclick={(e) => openModal("Empty Author", "empty author", e.currentTarget)}
            >
              Empty Author
            </button>
            <button
              type="button"
              id="opener-error"
              onclick={(e) => openModal("Error Author", "error author", e.currentTarget)}
            >
              Error Author
            </button>

            <AuthorBacklistModal
              {open}
              {author}
              {authorKey}
              {opener}
              profileId="profile-1"
              activeView="discover"
              {followedAuthors}
              {mutedAuthors}
              {setPending}
              {isPending}
              {announceActionError}
              {optimisticFollowAuthor}
              {optimisticUnfollowAuthor}
              {optimisticMuteAuthor}
              {optimisticUnmuteAuthor}
              {optimisticDecision}
              onFilterCurrentTab={(name) => {
                filterTabCalls = [...filterTabCalls, name];
              }}
              onFilterInView={(target, name) => {
                filterBucketCalls = [...filterBucketCalls, { target, author: name }];
              }}
              onClose={() => {
                open = false;
              }}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_author_modal_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_AuthorModalHost.svelte";

          let errorAttempt = 0;
          const authorNotes = new Map<string, { note: string; updated_at: string | null }>();
          const win = window as unknown as Record<string, unknown>;
          win.__enableNetworkFormActions = true;
          let nextActionMode: "success" | "failure" | "error" | "deferred-failure" = "success";
          let nextActionMessage = "Action failed.";
          let releaseDeferredAction: (() => void) | null = null;

          win.__setActionBehavior = (
            mode: "success" | "failure" | "error" | "deferred-failure",
            message = "Action failed.",
          ) => {
            nextActionMode = mode;
            nextActionMessage = message;
            releaseDeferredAction = null;
          };
          win.__releaseDeferredAction = () => {
            const fn = releaseDeferredAction;
            releaseDeferredAction = null;
            fn?.();
          };

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = new URL(
              typeof input === "string"
                ? input
                : input instanceof URL
                  ? input.href
                  : input.url,
              window.location.href,
            );
            if (url.search.startsWith("?/")) {
              const mode = nextActionMode;
              const message = nextActionMessage;
              if (mode === "deferred-failure") {
                await new Promise<void>((resolve) => {
                  releaseDeferredAction = resolve;
                });
                return new Response(
                  JSON.stringify({
                    type: "failure",
                    status: 500,
                    data: { message },
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }
              if (mode === "failure") {
                return new Response(
                  JSON.stringify({
                    type: "failure",
                    status: 400,
                    data: { message },
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }
              if (mode === "error") {
                return new Response(
                  JSON.stringify({
                    type: "error",
                    status: 500,
                    error: { message },
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }
              let id = 0;
              let status = "";
              if (init?.body instanceof FormData) {
                id = Number(init.body.get("id"));
                status = String(init.body.get("status") ?? "");
              }
              const deltaBooks =
                url.search.includes("?/decide") && Number.isInteger(id) && id > 0 && status
                  ? [{ id, status }]
                  : [];
              return new Response(
                JSON.stringify({
                  type: "success",
                  status: 200,
                  data: deltaBooks.length > 0 ? { delta: { books: deltaBooks } } : {},
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            if (url.pathname === "/api/entity-notes" && init?.method?.toUpperCase() === "PUT") {
              const payload = JSON.parse(String(init.body ?? "{}")) as {
                entity_type?: string;
                entity_key?: string;
                note?: string;
              };
              const key = String(payload.entity_key ?? "").trim().toLowerCase();
              const note = String(payload.note ?? "").trim();
              const updatedAt = note ? "2026-04-15 12:00:00" : null;
              if (note) {
                authorNotes.set(key, { note, updated_at: updatedAt });
              } else {
                authorNotes.delete(key);
              }
              return new Response(
                JSON.stringify({
                  entity_type: payload.entity_type ?? "author",
                  entity_key: key,
                  note,
                  updated_at: updatedAt,
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            if (url.pathname === "/api/authors/summary") {
              const authorParam = url.searchParams.get("author") ?? "";
              if (authorParam === "Error Author") {
                errorAttempt += 1;
                if (errorAttempt === 1) {
                  return new Response(
                    JSON.stringify({ message: "Temporary engine outage" }),
                    { status: 503, headers: { "content-type": "application/json" } },
                  );
                }
              }
              if (authorParam === "Ursula K. Le Guin") {
                return new Response(
                  JSON.stringify({
                    display_name: "Ursula K. Le Guin",
                    canonical_key: "ursula k. le guin",
                    followed: false,
                    muted: false,
                    read_count: 0,
                    average_rating: null,
                    upcoming_count: 0,
                    counts: { read: 0, shortlist: 0, discover: 1, past_decisions: 0 },
                    read: [],
                    shortlist: [],
                    discover: [
                      {
                        id: 501,
                        title: "The Left Hand of Darkness",
                        author: "Ursula K. Le Guin",
                        status: "recommended",
                        release_date: "1969-03-01",
                        date_kind: "publication",
                        first_publication_year: 1969,
                        release_status: "published",
                        series_label: "Hainish Cycle #4",
                        series_name: "Hainish Cycle",
                        series_volume: "4",
                        series_continuation: false,
                        score: 96,
                        cover_url: null,
                        source_name: "Feed B",
                        recommendation_run_id: 9,
                      },
                    ],
                    past_decisions: [],
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }
              if (authorParam === "Empty Author") {
                return new Response(
                  JSON.stringify({
                    display_name: "Empty Author",
                    canonical_key: "empty author",
                    followed: false,
                    muted: false,
                    read_count: 0,
                    average_rating: null,
                    upcoming_count: 0,
                    counts: { read: 0, shortlist: 0, discover: 0, past_decisions: 0 },
                    read: [],
                    shortlist: [],
                    discover: [],
                    past_decisions: [],
                  }),
                  { status: 200, headers: { "content-type": "application/json" } },
                );
              }
              return new Response(
                JSON.stringify({
                  display_name: "Tamsyn Muir",
                  canonical_key: "tamsyn muir",
                  followed: false,
                  muted: false,
                  note: authorNotes.get("tamsyn muir")?.note ?? "",
                  note_updated_at: authorNotes.get("tamsyn muir")?.updated_at ?? null,
                  read_count: 1,
                  average_rating: 5.0,
                  upcoming_count: 1,
                  counts: { read: 1, shortlist: 1, discover: 1, past_decisions: 1 },
                  read: [
                    {
                      id: 101,
                      title: "Gideon the Ninth (The Locked Tomb, #1)",
                      author: "Tamsyn Muir",
                      additional_authors: null,
                      rating: 5.0,
                      read_at: "2024-01-10",
                      series_label: "The Locked Tomb #1",
                      series_name: "The Locked Tomb",
                      series_volume: "1",
                      exclude_from_recommendations: false,
                      tags: [],
                    },
                  ],
                  shortlist: [
                    {
                      id: 201,
                      title: "Alecto the Ninth (The Locked Tomb, #4)",
                      author: "Tamsyn Muir",
                      status: "saved",
                      release_date: "2027-06-15",
                      date_kind: "publication",
                      first_publication_year: 2027,
                      release_status: "upcoming",
                      series_label: "The Locked Tomb #4",
                      series_name: "The Locked Tomb",
                      series_volume: "4",
                      series_continuation: true,
                      score: 94,
                      cover_url: null,
                      source_name: "Feed A",
                      recommendation_run_id: null,
                    },
                  ],
                  discover: [
                    {
                      id: 301,
                      title: "Princess Floralinda and the Forty-Flight Tower",
                      author: "Tamsyn Muir",
                      status: "recommended",
                      release_date: "2020-10-31",
                      date_kind: "publication",
                      first_publication_year: 2020,
                      release_status: "published",
                      series_label: null,
                      series_name: null,
                      series_volume: null,
                      series_continuation: false,
                      score: 89,
                      cover_url: null,
                      source_name: "Feed A",
                      recommendation_run_id: 7,
                    },
                  ],
                  past_decisions: [
                    {
                      id: 401,
                      title: "Deferred Muir Title",
                      author: "Tamsyn Muir",
                      status: "maybe_later",
                      release_date: "2021-01-01",
                      date_kind: "publication",
                      first_publication_year: 2021,
                      release_status: "published",
                      series_label: null,
                      series_name: null,
                      series_volume: null,
                      series_continuation: false,
                      score: 70,
                      cover_url: null,
                      source_name: "Feed A",
                      recommendation_run_id: null,
                    },
                  ],
                }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            return new Response(JSON.stringify({}), { status: 200 });
          };

          mount(Host, { target: document.getElementById("app")! });
        `,
      },
    });
    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  it("renders all four buckets with upcoming release badge and returns focus to opener on close", async () => {
    const result = await session.evaluate<{
      title: string;
      readText: string;
      shortlistText: string;
      discoverText: string;
      pastText: string;
      hasUpcomingBadge: boolean;
      returnedFocusId: string | null;
    }>(`(async () => {
      const opener = document.getElementById("opener-muir");
      opener.focus();
      opener.click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-bucket="read"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const title = document.getElementById("author-backlist-modal-title")?.textContent?.trim() ?? "";
      const readText = document.querySelector('[data-author-bucket="read"]')?.textContent ?? "";
      const shortlistText = document.querySelector('[data-author-bucket="shortlist"]')?.textContent ?? "";
      const discoverText = document.querySelector('[data-author-bucket="discover"]')?.textContent ?? "";
      const pastText = document.querySelector('[data-author-bucket="past_decisions"]')?.textContent ?? "";
      const hasUpcomingBadge = Boolean(document.querySelector('[data-upcoming-release-badge="201"]'));

      document.querySelector('[data-author-modal-close]').click();
      await new Promise((r) => setTimeout(r, 50));
      return {
        title,
        readText,
        shortlistText,
        discoverText,
        pastText,
        hasUpcomingBadge,
        returnedFocusId: document.activeElement?.id ?? null,
      };
    })()`);

    expect(result.title).toBe("Tamsyn Muir");
    expect(result.readText).toContain("Gideon the Ninth");
    expect(result.shortlistText).toContain("Alecto the Ninth");
    expect(result.discoverText).toContain("Princess Floralinda");
    expect(result.pastText).toContain("Deferred Muir Title");
    expect(result.pastText).toContain("Snoozed");
    expect(result.hasUpcomingBadge).toBe(true);
    expect(result.returnedFocusId).toBe("opener-muir");
  });

  it("reconciles Follow and Mute state reactively with parent author preference lists", async () => {
    const result = await session.evaluate<{
      initialFollowPressed: string | null;
      initialMutePressed: string | null;
      afterFollowPressed: string | null;
      hasFollowingBadge: boolean;
      afterMutePressed: string | null;
      hasMutedBadge: boolean;
    }>(`(async () => {
      const opener = document.getElementById("opener-muir");
      opener.click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-modal-follow-toggle]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const initialFollowPressed = document.querySelector('[data-author-modal-follow-toggle]')?.getAttribute("aria-pressed");
      const initialMutePressed = document.querySelector('[data-author-modal-mute-toggle]')?.getAttribute("aria-pressed");

      window.__setAuthorPrefs([{ key: "tamsyn muir", name: "Tamsyn Muir" }], []);
      await new Promise((r) => setTimeout(r, 30));
      const afterFollowPressed = document.querySelector('[data-author-modal-follow-toggle]')?.getAttribute("aria-pressed");
      const hasFollowingBadge = Boolean(document.querySelector('[data-author-modal-following-badge]'));

      window.__setAuthorPrefs([], [{ key: "tamsyn muir", name: "Tamsyn Muir" }]);
      await new Promise((r) => setTimeout(r, 30));
      const afterMutePressed = document.querySelector('[data-author-modal-mute-toggle]')?.getAttribute("aria-pressed");
      const hasMutedBadge = Boolean(document.querySelector('[data-author-modal-muted-badge]'));

      document.querySelector('[data-author-modal-close]').click();
      await new Promise((r) => setTimeout(r, 30));
      return {
        initialFollowPressed,
        initialMutePressed,
        afterFollowPressed,
        hasFollowingBadge,
        afterMutePressed,
        hasMutedBadge,
      };
    })()`);

    expect(result.initialFollowPressed).toBe("false");
    expect(result.initialMutePressed).toBe("false");
    expect(result.afterFollowPressed).toBe("true");
    expect(result.hasFollowingBadge).toBe(true);
    expect(result.afterMutePressed).toBe("true");
    expect(result.hasMutedBadge).toBe(true);
  });

  it("shows retryable error state and recovers on retry, and renders empty state", async () => {
    const result = await session.evaluate<{
      sawError: boolean;
      errorMessage: string;
      recoveredReadBucket: boolean;
      sawEmpty: boolean;
      filterTabCalls: string[];
    }>(`(async () => {
      document.getElementById("opener-error").click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-modal-error]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const errorEl = document.querySelector('[data-author-modal-error]');
      const sawError = Boolean(errorEl);
      const errorMessage = errorEl?.textContent ?? "";

      document.querySelector('[data-author-modal-retry]').click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-bucket="read"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const recoveredReadBucket = Boolean(document.querySelector('[data-author-bucket="read"]'));

      document.querySelector('[data-author-modal-filter-tab]').click();
      await new Promise((r) => setTimeout(r, 30));

      document.getElementById("opener-empty").click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-modal-empty]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const sawEmpty = Boolean(document.querySelector('[data-author-modal-empty]'));
      document.querySelector('[data-author-modal-close]').click();
      await new Promise((r) => setTimeout(r, 30));
      return {
        sawError,
        errorMessage,
        recoveredReadBucket,
        sawEmpty,
        filterTabCalls: window.__getModalHostState().filterTabCalls,
      };
    })()`);

    expect(result.sawError).toBe(true);
    expect(result.errorMessage).toContain("Temporary engine outage");
    expect(result.recoveredReadBucket).toBe(true);
    expect(result.sawEmpty).toBe(true);
    expect(result.filterTabCalls).toEqual(["Tamsyn Muir"]);
  });

  it("reconciles off-page Shortlist removal and Past Decisions/Discover transitions while keeping the modal open", async () => {
    const result = await session.evaluate<{
      afterRemove: {
        open: boolean;
        shortlistTotalCount: number;
        hydratedSlices: { discover: boolean; saved: boolean; decisions: boolean; history: boolean };
        shortlistHas201: boolean;
        discoverHas201: boolean;
      };
      afterPass: {
        hydratedSlices: { discover: boolean; saved: boolean; decisions: boolean; history: boolean };
        pastHas301: boolean;
      };
    }>(`(async () => {
      window.__setActionBehavior("success");
      window.__resetWorkspaceState({
        hydratedSlices: { discover: true, saved: false, decisions: true, history: false },
        workspaceShortlistCount: 1,
      });
      document.getElementById("opener-muir").click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-bucket="shortlist"] [data-author-book-id="201"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }

      // Click Remove on off-page shortlisted book 201
      const removeBtn = document.querySelector('[data-author-bucket="shortlist"] [data-author-book-id="201"] button[type="submit"]');
      removeBtn.click();
      for (let i = 0; i < 40; i += 1) {
        if (window.__getModalHostState().shortlistTotalCount === 0) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const afterRemoveState = window.__getModalHostState();
      const afterRemove = {
        open: afterRemoveState.open,
        shortlistTotalCount: afterRemoveState.shortlistTotalCount,
        hydratedSlices: afterRemoveState.hydratedSlices,
        shortlistHas201: Boolean(document.querySelector('[data-author-bucket="shortlist"] [data-author-book-id="201"]')),
        discoverHas201: Boolean(document.querySelector('[data-author-bucket="discover"] [data-author-book-id="201"]')),
      };

      // Reset hydratedSlices to all true, then click Pass on off-page discover book 301
      window.__resetWorkspaceState({
        hydratedSlices: { discover: true, saved: true, decisions: true, history: false },
        workspaceShortlistCount: 0,
      });
      const passBtn = document.querySelector('[data-author-bucket="discover"] [data-author-book-id="301"] button[title="Pass"]');
      passBtn.click();
      for (let i = 0; i < 40; i += 1) {
        if (!window.__getModalHostState().hydratedSlices.decisions) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const afterPassState = window.__getModalHostState();
      const afterPass = {
        hydratedSlices: afterPassState.hydratedSlices,
        pastHas301: Boolean(document.querySelector('[data-author-bucket="past_decisions"] [data-author-book-id="301"]')),
      };

      document.querySelector('[data-author-modal-close]').click();
      await new Promise((r) => setTimeout(r, 30));
      return { afterRemove, afterPass };
    })()`);

    expect(result.afterRemove.open).toBe(true);
    expect(result.afterRemove.shortlistTotalCount).toBe(0);
    expect(result.afterRemove.hydratedSlices.discover).toBe(false);
    expect(result.afterRemove.hydratedSlices.decisions).toBe(true);
    expect(result.afterRemove.shortlistHas201).toBe(false);
    expect(result.afterRemove.discoverHas201).toBe(true);

    expect(result.afterPass.hydratedSlices.discover).toBe(false);
    expect(result.afterPass.hydratedSlices.decisions).toBe(false);
    expect(result.afterPass.hydratedSlices.saved).toBe(true);
    expect(result.afterPass.pastHas301).toBe(true);
  });

  it("shows InlineAlert inside the dialog on failed modal actions, clears on recovery, and falls back to page error toast when closed", async () => {
    const result = await session.evaluate<{
      decideAlertText: string;
      decideAlertInsideDialog: boolean;
      decideRolledBackBook301InDiscover: boolean;
      decideAnnouncedErrors: string[];
      followAlertText: string;
      followRolledBackPressed: string | null;
      muteAlertText: string;
      muteRolledBackPressed: string | null;
      clearedAfterSuccess: boolean;
      closedFallbackAnnouncedErrors: string[];
      closedModalAlertPresent: boolean;
    }>(`(async () => {
      window.__setAuthorPrefs([], []);
      window.__resetWorkspaceState();
      document.getElementById("opener-muir").click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-modal-shortlist="301"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }

      // 1. Failed ?/decide rolls back book 301 to Discover and renders InlineAlert inside <dialog>
      window.__setActionBehavior("failure", "Could not save shortlist decision.");
      document.querySelector('[data-author-modal-shortlist="301"]').click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-modal-action-error] [role="alert"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const decideAlertEl = document.querySelector('[data-author-modal-action-error] [role="alert"]');
      const decideAlertText = decideAlertEl?.textContent?.trim() ?? "";
      const decideAlertInsideDialog = Boolean(decideAlertEl?.closest("dialog"));
      const decideRolledBackBook301InDiscover = Boolean(
        document.querySelector('[data-author-bucket="discover"] [data-author-book-id="301"]'),
      );
      const decideAnnouncedErrors = window.__getModalHostState().announcedErrors;

      // 2. Failed ?/followAuthor rolls back follow state and shows InlineAlert inside <dialog>
      window.__setActionBehavior("error", "Follow service unavailable.");
      document.querySelector('[data-author-modal-follow-toggle]').click();
      for (let i = 0; i < 40; i += 1) {
        const text = document.querySelector('[data-author-modal-action-error] [role="alert"]')?.textContent ?? "";
        if (text.includes("Follow service unavailable.")) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const followAlertText =
        document.querySelector('[data-author-modal-action-error] [role="alert"]')?.textContent?.trim() ?? "";
      const followRolledBackPressed =
        document.querySelector('[data-author-modal-follow-toggle]')?.getAttribute("aria-pressed") ?? null;

      // 3. Failed ?/muteAuthor rolls back mute state and shows InlineAlert inside <dialog>
      window.__setActionBehavior("failure", "Mute request rejected.");
      document.querySelector('[data-author-modal-mute-toggle]').click();
      for (let i = 0; i < 40; i += 1) {
        const text = document.querySelector('[data-author-modal-action-error] [role="alert"]')?.textContent ?? "";
        if (text.includes("Mute request rejected.")) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const muteAlertText =
        document.querySelector('[data-author-modal-action-error] [role="alert"]')?.textContent?.trim() ?? "";
      const muteRolledBackPressed =
        document.querySelector('[data-author-modal-mute-toggle]')?.getAttribute("aria-pressed") ?? null;

      // 4. Subsequent successful modal action clears the InlineAlert
      window.__setActionBehavior("success");
      document.querySelector('[data-author-modal-shortlist="301"]').click();
      for (let i = 0; i < 40; i += 1) {
        if (!document.querySelector('[data-author-modal-action-error]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const clearedAfterSuccess = !document.querySelector('[data-author-modal-action-error]');

      // 5. Failed modal action that settles after closing dialog falls back to announceActionError
      window.__setActionBehavior("deferred-failure", "Delayed failure after close.");
      document.querySelector('[data-author-modal-follow-toggle]').click();
      await new Promise((r) => setTimeout(r, 30));
      document.querySelector('[data-author-modal-close]').click();
      await new Promise((r) => setTimeout(r, 30));
      window.__releaseDeferredAction();
      for (let i = 0; i < 40; i += 1) {
        if (window.__getModalHostState().announcedErrors.length > 0) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const closedFallbackAnnouncedErrors = window.__getModalHostState().announcedErrors;
      const closedModalAlertPresent = Boolean(document.querySelector('[data-author-modal-action-error]'));

      return {
        decideAlertText,
        decideAlertInsideDialog,
        decideRolledBackBook301InDiscover,
        decideAnnouncedErrors,
        followAlertText,
        followRolledBackPressed,
        muteAlertText,
        muteRolledBackPressed,
        clearedAfterSuccess,
        closedFallbackAnnouncedErrors,
        closedModalAlertPresent,
      };
    })()`);

    expect(result.decideAlertText).toBe("Could not save shortlist decision.");
    expect(result.decideAlertInsideDialog).toBe(true);
    expect(result.decideRolledBackBook301InDiscover).toBe(true);
    expect(result.decideAnnouncedErrors).toEqual([]);
    expect(result.followAlertText).toBe("Follow service unavailable.");
    expect(result.followRolledBackPressed).toBe("false");
    expect(result.muteAlertText).toBe("Mute request rejected.");
    expect(result.muteRolledBackPressed).toBe("false");
    expect(result.clearedAfterSuccess).toBe(true);
    expect(result.closedFallbackAnnouncedErrors).toEqual(["Delayed failure after close."]);
    expect(result.closedModalAlertPresent).toBe(false);
  });

  it("keeps focus inside the dialog across Shortlist, Discover, Past Decisions bucket moves, empty-bucket fallback, and failed rollback", async () => {
    const result = await session.evaluate<{
      afterShortlistEmpty: {
        insideDialog: boolean;
        focusedClose: boolean;
      };
      afterDiscoverPassOne: {
        insideDialog: boolean;
        focusedBucket: string | null;
        focusedBookId: string | null;
      };
      afterDiscoverEmpty: {
        insideDialog: boolean;
        focusedClose: boolean;
      };
      afterPastRestore: {
        insideDialog: boolean;
        focusedBucket: string | null;
        focusedBookId: string | null;
      };
      afterRollback: {
        insideDialog: boolean;
        notBody: boolean;
        focusedBucket: string | null;
        focusedBookId: string | null;
      };
    }>(`(async () => {
      window.__setAuthorPrefs([], []);
      window.__resetWorkspaceState();
      window.__setActionBehavior("success");
      document.getElementById("opener-muir").click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-bucket="shortlist"] [data-author-book-id="201"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }

      const dialog = document.querySelector("dialog[open]");
      const isInsideDialog = () =>
        Boolean(dialog && document.activeElement && dialog.contains(document.activeElement) && document.activeElement !== dialog);

      // 1. Shortlist removal empties Shortlist -> falls back to close button; book 201 moves to Discover ([201, 301])
      const shortlistRemoveBtn = document.querySelector(
        '[data-author-bucket="shortlist"] [data-author-book-id="201"] button[type="submit"]',
      );
      shortlistRemoveBtn.focus();
      shortlistRemoveBtn.click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-bucket="discover"] [data-author-book-id="201"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      await new Promise((r) => setTimeout(r, 30));
      const afterShortlistEmpty = {
        insideDialog: isInsideDialog(),
        focusedClose: Boolean(document.activeElement?.hasAttribute("data-author-modal-close")),
      };

      // 2. Discover action ("Pass") on 201 when 301 remains -> focuses remaining Discover row 301
      const discoverPassOneBtn = document.querySelector(
        '[data-author-bucket="discover"] [data-author-book-id="201"] button[title="Pass"]',
      );
      discoverPassOneBtn.focus();
      discoverPassOneBtn.click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-bucket="past_decisions"] [data-author-book-id="201"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      await new Promise((r) => setTimeout(r, 30));
      const afterDiscoverPassOne = {
        insideDialog: isInsideDialog(),
        focusedBucket: document.activeElement?.closest("[data-author-bucket]")?.getAttribute("data-author-bucket") ?? null,
        focusedBookId: document.activeElement?.closest("[data-author-book-id]")?.getAttribute("data-author-book-id") ?? null,
      };

      // 3. Discover action ("Pass") on last Discover book 301 -> empties Discover, falls back to close button
      const discoverPassBtn = document.querySelector(
        '[data-author-bucket="discover"] [data-author-book-id="301"] button[title="Pass"]',
      );
      discoverPassBtn.focus();
      discoverPassBtn.click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-bucket="past_decisions"] [data-author-book-id="301"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      await new Promise((r) => setTimeout(r, 30));
      const afterDiscoverEmpty = {
        insideDialog: isInsideDialog(),
        focusedClose: Boolean(document.activeElement?.hasAttribute("data-author-modal-close")),
      };

      // 4. Past Decisions action ("Restore") on 301 when 201 & 401 remain -> focuses remaining Past Decisions row 201
      const pastRestoreBtn = document.querySelector(
        '[data-author-bucket="past_decisions"] [data-author-book-id="301"] button[aria-label^="Restore"]',
      );
      pastRestoreBtn.focus();
      pastRestoreBtn.click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-bucket="discover"] [data-author-book-id="301"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      await new Promise((r) => setTimeout(r, 30));
      const afterPastRestore = {
        insideDialog: isInsideDialog(),
        focusedBucket: document.activeElement?.closest("[data-author-bucket]")?.getAttribute("data-author-bucket") ?? null,
        focusedBookId: document.activeElement?.closest("[data-author-book-id]")?.getAttribute("data-author-book-id") ?? null,
      };

      // 5. Failed optimistic rollback restores focus instead of dropping to document.body
      window.__setActionBehavior("deferred-failure", "Rollback focus test failure.");
      const discoverShortlistBtn = document.querySelector(
        '[data-author-bucket="discover"] [data-author-book-id="301"] [data-author-modal-shortlist="301"]',
      );
      discoverShortlistBtn.focus();
      discoverShortlistBtn.click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-bucket="shortlist"] [data-author-book-id="301"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      // Move focus onto the optimistically moved row in Shortlist before rollback unmounts it
      const movedRowBtn = document.querySelector(
        '[data-author-bucket="shortlist"] [data-author-book-id="301"] button[type="submit"]',
      );
      movedRowBtn.focus();
      window.__releaseDeferredAction();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-bucket="discover"] [data-author-book-id="301"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      await new Promise((r) => setTimeout(r, 30));
      const afterRollback = {
        insideDialog: isInsideDialog(),
        notBody: document.activeElement !== document.body,
        focusedBucket: document.activeElement?.closest("[data-author-bucket]")?.getAttribute("data-author-bucket") ?? null,
        focusedBookId: document.activeElement?.closest("[data-author-book-id]")?.getAttribute("data-author-book-id") ?? null,
      };

      document.querySelector('[data-author-modal-close]').click();
      await new Promise((r) => setTimeout(r, 30));
      return {
        afterShortlistEmpty,
        afterDiscoverPassOne,
        afterDiscoverEmpty,
        afterPastRestore,
        afterRollback,
      };
    })()`);

    expect(result.afterShortlistEmpty).toEqual({
      insideDialog: true,
      focusedClose: true,
    });
    expect(result.afterDiscoverPassOne).toEqual({
      insideDialog: true,
      focusedBucket: "discover",
      focusedBookId: "301",
    });
    expect(result.afterDiscoverEmpty).toEqual({
      insideDialog: true,
      focusedClose: true,
    });
    expect(result.afterPastRestore).toEqual({
      insideDialog: true,
      focusedBucket: "past_decisions",
      focusedBookId: "201",
    });
    expect(result.afterRollback).toEqual({
      insideDialog: true,
      notBody: true,
      focusedBucket: "discover",
      focusedBookId: "301",
    });
  });

  it("forwards parent commit cleanup after successful modal decisions", async () => {
    const result = await session.evaluate<{
      afterSaveOverrides: Record<number, string>;
      afterSaveCommitCount: number;
      afterSaveRollbackCount: number;
      afterRemoveOverrides: Record<number, string>;
      afterRemoveCommitCount: number;
      afterRemoveRollbackCount: number;
      book301BackInDiscover: boolean;
    }>(`(async () => {
      window.__setAuthorPrefs([], []);
      window.__resetWorkspaceState();
      window.__setActionBehavior("success");
      document.getElementById("opener-muir").click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-modal-shortlist="301"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }

      document.querySelector('[data-author-modal-shortlist="301"]').click();
      for (let i = 0; i < 40; i += 1) {
        if (window.__getModalHostState().decisionCommitCount === 1) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const afterSaveState = window.__getModalHostState();

      const removeShortlistBtn = document.querySelector(
        '[data-author-bucket="shortlist"] [data-author-book-id="301"] button[type="submit"]',
      );
      removeShortlistBtn.click();
      for (let i = 0; i < 40; i += 1) {
        if (window.__getModalHostState().decisionCommitCount === 2) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const afterRemoveState = window.__getModalHostState();
      const book301BackInDiscover = Boolean(
        document.querySelector('[data-author-bucket="discover"] [data-author-book-id="301"]'),
      );

      document.querySelector('[data-author-modal-close]').click();
      await new Promise((r) => setTimeout(r, 30));
      return {
        afterSaveOverrides: afterSaveState.bookStatusOverrides,
        afterSaveCommitCount: afterSaveState.decisionCommitCount,
        afterSaveRollbackCount: afterSaveState.decisionRollbackCount,
        afterRemoveOverrides: afterRemoveState.bookStatusOverrides,
        afterRemoveCommitCount: afterRemoveState.decisionCommitCount,
        afterRemoveRollbackCount: afterRemoveState.decisionRollbackCount,
        book301BackInDiscover,
      };
    })()`);

    expect(result.afterSaveOverrides).toEqual({});
    expect(result.afterSaveCommitCount).toBe(1);
    expect(result.afterSaveRollbackCount).toBe(0);
    expect(result.afterRemoveOverrides).toEqual({});
    expect(result.afterRemoveCommitCount).toBe(2);
    expect(result.afterRemoveRollbackCount).toBe(0);
    expect(result.book301BackInDiscover).toBe(true);
  });

  it("rolls back parent overrides without overwriting a newly opened author when an earlier decision fails", async () => {
    const result = await session.evaluate<{
      inFlightOverrides: Record<number, string>;
      headingAfterRollback: string;
      authorBBookPresent: boolean;
      authorABookPresent: boolean;
      inlineAlertPresent: boolean;
      overridesAfterRollback: Record<number, string>;
      rollbackCount: number;
      announcedErrors: string[];
    }>(`(async () => {
      window.__setAuthorPrefs([], []);
      window.__resetWorkspaceState();
      window.__setActionBehavior("deferred-failure", "Author A decision failed.");
      document.getElementById("opener-muir").click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-modal-shortlist="301"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }

      document.querySelector('[data-author-modal-shortlist="301"]').click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-bucket="shortlist"] [data-author-book-id="301"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const inFlightOverrides = window.__getModalHostState().bookStatusOverrides;

      // Switch directly to Author B while Author A's decision request is still in flight
      window.__openAuthor("Ursula K. Le Guin", "ursula k. le guin");
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-bucket="discover"] [data-author-book-id="501"]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }

      // Settle Author A's failing request
      window.__releaseDeferredAction();
      for (let i = 0; i < 40; i += 1) {
        if (window.__getModalHostState().announcedErrors.length > 0) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      await new Promise((r) => setTimeout(r, 30));

      const afterState = window.__getModalHostState();
      const headingAfterRollback =
        document.getElementById("author-backlist-modal-title")?.textContent?.trim() ?? "";
      const authorBBookPresent = Boolean(
        document.querySelector('[data-author-bucket="discover"] [data-author-book-id="501"]'),
      );
      const authorABookPresent = Boolean(
        document.querySelector('[data-author-book-id="301"], [data-author-book-id="201"]'),
      );
      const inlineAlertPresent = Boolean(document.querySelector('[data-author-modal-action-error]'));

      document.querySelector('[data-author-modal-close]').click();
      await new Promise((r) => setTimeout(r, 30));
      return {
        inFlightOverrides,
        headingAfterRollback,
        authorBBookPresent,
        authorABookPresent,
        inlineAlertPresent,
        overridesAfterRollback: afterState.bookStatusOverrides,
        rollbackCount: afterState.decisionRollbackCount,
        announcedErrors: afterState.announcedErrors,
      };
    })()`);

    expect(result.inFlightOverrides).toEqual({ 301: "saved" });
    expect(result.headingAfterRollback).toBe("Ursula K. Le Guin");
    expect(result.authorBBookPresent).toBe(true);
    expect(result.authorABookPresent).toBe(false);
    expect(result.inlineAlertPresent).toBe(false);
    expect(result.overridesAfterRollback).toEqual({});
    expect(result.rollbackCount).toBe(1);
    expect(result.announcedErrors).toEqual(["Author A decision failed."]);
  });
  it("supports adding, persisting across reopen, and clearing an author note", async () => {
    const result = await session.evaluate<{
      sawEmpty: boolean;
      savedText: string;
      focusAfterSaveIsEditBtn: boolean;
      persistedAfterReopen: string;
      clearedShowsEmpty: boolean;
    }>(`(async () => {
      document.getElementById("opener-muir").click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-modal-note-section]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }

      const sawEmpty = Boolean(document.querySelector('[data-author-modal-note-empty]'));

      document.querySelector('[data-author-modal-note-edit]').click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-modal-note-input]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }

      const input = document.querySelector('[data-author-modal-note-input]');
      input.value = "Voice-driven space necromancy.";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector('[data-author-modal-note-save]').click();

      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-modal-note-text]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      await new Promise((r) => setTimeout(r, 30));
      const savedText = document.querySelector('[data-author-modal-note-text]')?.textContent?.trim() ?? "";
      const focusAfterSaveIsEditBtn = Boolean(
        document.activeElement?.hasAttribute("data-author-modal-note-edit"),
      );

      // Close and reopen to verify note reloads from GET /api/authors/summary
      document.querySelector('[data-author-modal-close]').click();
      await new Promise((r) => setTimeout(r, 40));
      document.getElementById("opener-muir").click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-modal-note-text]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const persistedAfterReopen =
        document.querySelector('[data-author-modal-note-text]')?.textContent?.trim() ?? "";

      // Clear the note
      document.querySelector('[data-author-modal-note-edit]').click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-modal-note-clear]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      document.querySelector('[data-author-modal-note-clear]').click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-modal-note-empty]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      const clearedShowsEmpty = Boolean(document.querySelector('[data-author-modal-note-empty]'));

      document.querySelector('[data-author-modal-close]').click();
      await new Promise((r) => setTimeout(r, 30));
      return {
        sawEmpty,
        savedText,
        focusAfterSaveIsEditBtn,
        persistedAfterReopen,
        clearedShowsEmpty,
      };
    })()`);

    expect(result.sawEmpty).toBe(true);
    expect(result.savedText).toBe("Voice-driven space necromancy.");
    expect(result.focusAfterSaveIsEditBtn).toBe(true);
    expect(result.persistedAfterReopen).toBe("Voice-driven space necromancy.");
    expect(result.clearedShowsEmpty).toBe(true);
  });

  it("treats label-mode author rules as unmuted and hide-mode rules as muted", async () => {
    const result = await session.evaluate<{
      labelText: string;
      labelPressed: string | null;
      labelAria: string | null;
      labelAction: string | null;
      hideText: string;
      hidePressed: string | null;
      hideAria: string | null;
      hideAction: string | null;
    }>(`(async () => {
      window.__setAuthorPrefs(
        [{ key: "tamsyn muir", name: "Tamsyn Muir" }],
        [
          {
            key: "tamsyn muir",
            name: "Tamsyn Muir",
            mode: "label",
            label_text: "Wait for paperback",
          },
        ],
      );
      document.getElementById("opener-muir").click();
      for (let i = 0; i < 40; i += 1) {
        if (document.querySelector('[data-author-modal-mute-toggle]')) break;
        await new Promise((r) => setTimeout(r, 25));
      }
      await new Promise((r) => setTimeout(r, 30));

      const btnForLabel = document.querySelector('[data-author-modal-mute-toggle]');
      const formForLabel = btnForLabel?.closest("form");
      const labelText = btnForLabel?.textContent?.trim() ?? "";
      const labelPressed = btnForLabel?.getAttribute("aria-pressed") ?? null;
      const labelAria = btnForLabel?.getAttribute("aria-label") ?? null;
      const labelAction = formForLabel?.getAttribute("action") ?? null;

      window.__setAuthorPrefs(
        [],
        [{ key: "tamsyn muir", name: "Tamsyn Muir", mode: "hide" }],
      );
      await new Promise((r) => setTimeout(r, 40));

      const btnForHide = document.querySelector('[data-author-modal-mute-toggle]');
      const formForHide = btnForHide?.closest("form");
      const hideText = btnForHide?.textContent?.trim() ?? "";
      const hidePressed = btnForHide?.getAttribute("aria-pressed") ?? null;
      const hideAria = btnForHide?.getAttribute("aria-label") ?? null;
      const hideAction = formForHide?.getAttribute("action") ?? null;

      document.querySelector('[data-author-modal-close]').click();
      await new Promise((r) => setTimeout(r, 30));
      window.__setAuthorPrefs([], []);

      return {
        labelText,
        labelPressed,
        labelAria,
        labelAction,
        hideText,
        hidePressed,
        hideAria,
        hideAction,
      };
    })()`);

    expect(result.labelText).toBe("Mute author");
    expect(result.labelPressed).toBe("false");
    expect(result.labelAria).toBe("Mute Tamsyn Muir");
    expect(result.labelAction).toBe("?/muteAuthor");

    expect(result.hideText).toBe("Unmute author");
    expect(result.hidePressed).toBe("true");
    expect(result.hideAria).toBe("Unmute Tamsyn Muir");
    expect(result.hideAction).toBe("?/unmuteAuthor");
  });
});
