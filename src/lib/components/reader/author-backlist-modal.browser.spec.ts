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

            let open = $state(false);
            let author = $state("Tamsyn Muir");
            let authorKey = $state<string | null>("tamsyn muir");
            let opener = $state<Element | null>(null);
            let followedAuthors = $state<FollowedAuthor[]>([]);
            let mutedAuthors = $state<MutedAuthor[]>([]);
            let filterTabCalls = $state<string[]>([]);
            let filterBucketCalls = $state<Array<{ target: string; author: string }>>([]);

            function openModal(nextAuthor: string, nextKey: string | null, el: Element | null) {
              author = nextAuthor;
              authorKey = nextKey;
              opener = el;
              open = true;
            }

            const win = window as unknown as Record<string, unknown>;
            win.__setAuthorPrefs = (nextFollowed: FollowedAuthor[], nextMuted: MutedAuthor[]) => {
              followedAuthors = nextFollowed;
              mutedAuthors = nextMuted;
            };
            win.__getModalHostState = () => ({
              open,
              followedAuthors: [...followedAuthors],
              mutedAuthors: [...mutedAuthors],
              filterTabCalls: [...filterTabCalls],
              filterBucketCalls: [...filterBucketCalls],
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

          window.fetch = async (input: RequestInfo | URL) => {
            const url = new URL(
              typeof input === "string"
                ? input
                : input instanceof URL
                  ? input.href
                  : input.url,
              window.location.href,
            );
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
    expect(result.pastText).toContain("Maybe later");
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
});
