import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ContributorProfileModal in Chromium", () => {
  let session: CdpBrowserSession;
  let savedNotes: Record<string, { note: string; updated_at: string | null }> = {};

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_contributor_modal_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_ContributorModalHost.svelte": `
          <script lang="ts">
            import ContributorProfileModal from "./ContributorProfileModal.svelte";
            import type { ContributorRole } from "../../../routes/api/contributors/summary/+server.js";

            let open = $state(false);
            let role = $state<ContributorRole>("narrator");
            let name = $state("Moira Quirk");
            let opener = $state<Element | null>(null);
            let filterTabCalls = $state<string[]>([]);
            let filterBucketCalls = $state<Array<{ target: string; name: string }>>([]);

            function openModal(nextRole: ContributorRole, nextName: string, el: Element | null) {
              role = nextRole;
              name = nextName;
              opener = el;
              open = true;
            }

            Object.assign(window, {
              __getFilterTabCalls: () => [...filterTabCalls],
              __getFilterBucketCalls: () =>
                filterBucketCalls.map((item) => ({
                  target: item.target,
                  name: item.name,
                })),
              __resetCalls: () => {
                filterTabCalls = [];
                filterBucketCalls = [];
              },
            });
          </script>

          <div>
            <button
              type="button"
              id="open-narrator-btn"
              onclick={(e) => openModal("narrator", "Moira Quirk", e.currentTarget)}
            >
              Open Narrator
            </button>
            <button
              type="button"
              id="open-translator-btn"
              onclick={(e) => openModal("translator", "Emily Wilson", e.currentTarget)}
            >
              Open Translator
            </button>
          </div>

          <ContributorProfileModal
            {open}
            {role}
            {name}
            {opener}
            onFilterCurrentTab={(contributorName) => {
              filterTabCalls = [...filterTabCalls, contributorName];
            }}
            onFilterInView={(target, contributorName) => {
              filterBucketCalls = [...filterBucketCalls, { target, name: contributorName }];
            }}
            onClose={() => {
              open = false;
            }}
          />
        `,
        "src/lib/components/reader/__virtual_contributor_modal_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_ContributorModalHost.svelte";

          mount(Host, { target: document.getElementById("app")! });
        `,
      },
    });

    session = await CdpBrowserSession.launch(
      { width: 1280, height: 800 },
      {
        onRequest: async (req) => {
          if (req.url.pathname === "/api/contributors/summary") {
            const role = req.url.searchParams.get("role") ?? "narrator";
            const name = req.url.searchParams.get("name") ?? "Moira Quirk";
            const key = name.toLowerCase();
            const stored = savedNotes[`${role}:${key}`];
            return {
              status: 200,
              body: JSON.stringify({
                role,
                display_name: name,
                canonical_key: key,
                note: stored?.note ?? "",
                note_updated_at: stored?.updated_at ?? null,
                read_count: 2,
                average_rating: 4.5,
                counts: {
                  read: 2,
                  shortlist: 1,
                  discover: 1,
                  past_decisions: 1,
                },
                read: [
                  {
                    id: 1,
                    title: "Gideon the Ninth",
                    author: "Tamsyn Muir",
                    additional_authors: null,
                    rating: 5,
                    read_at: "2024-01-10",
                    series_label: "The Locked Tomb #1",
                    series_name: "The Locked Tomb",
                    series_volume: "1",
                    exclude_from_recommendations: false,
                    tags: [],
                  },
                  {
                    id: 2,
                    title: "Harrow the Ninth",
                    author: "Tamsyn Muir",
                    additional_authors: null,
                    rating: 4,
                    read_at: "2024-03-15",
                    series_label: "The Locked Tomb #2",
                    series_name: "The Locked Tomb",
                    series_volume: "2",
                    exclude_from_recommendations: false,
                    tags: [],
                  },
                ],
                shortlist: [
                  {
                    id: 10,
                    title: "Nona the Ninth",
                    author: "Tamsyn Muir",
                    status: "saved",
                    release_date: "2022-09-13",
                    date_kind: "publication",
                    first_publication_year: 2022,
                    release_status: "published",
                    series_label: "The Locked Tomb #3",
                    series_name: "The Locked Tomb",
                    series_volume: "3",
                    series_continuation: true,
                    score: 91,
                    cover_url: null,
                    source_name: "Feed A",
                    recommendation_run_id: null,
                  },
                ],
                discover: [
                  {
                    id: 11,
                    title: "Alecto the Ninth",
                    author: "Tamsyn Muir",
                    status: "recommended",
                    release_date: "2027-06-01",
                    date_kind: "publication",
                    first_publication_year: 2027,
                    release_status: "upcoming",
                    series_label: "The Locked Tomb #4",
                    series_name: "The Locked Tomb",
                    series_volume: "4",
                    series_continuation: true,
                    score: 95,
                    cover_url: null,
                    source_name: "Feed A",
                    recommendation_run_id: null,
                  },
                ],
                past_decisions: [
                  {
                    id: 12,
                    title: "Passed Audio",
                    author: "Other Author",
                    status: "rejected",
                    release_date: "2020-01-01",
                    date_kind: "publication",
                    first_publication_year: 2020,
                    release_status: "published",
                    series_label: null,
                    series_name: null,
                    series_volume: null,
                    series_continuation: false,
                    score: 50,
                    cover_url: null,
                    source_name: "Feed A",
                    recommendation_run_id: null,
                  },
                ],
              }),
            };
          }
          if (req.url.pathname === "/api/entity-notes" && req.method === "PUT") {
            const payload = JSON.parse(req.postData ?? "{}") as {
              entity_type: string;
              entity_key: string;
              display_name: string;
              note: string;
            };
            const mapKey = `${payload.entity_type}:${payload.entity_key.toLowerCase()}`;
            const updatedAt = payload.note ? "2026-12-26 20:00:00" : null;
            savedNotes[mapKey] = { note: payload.note, updated_at: updatedAt };
            return {
              status: 200,
              body: JSON.stringify({
                entity_type: payload.entity_type,
                entity_key: payload.entity_key.toLowerCase(),
                display_name: payload.display_name,
                note: payload.note,
                updated_at: updatedAt,
              }),
            };
          }
          return null;
        },
      },
    );
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  async function waitFor(expr: string, label: string) {
    const deadline = Date.now() + 5_000;
    while (Date.now() < deadline) {
      if (await session.evaluate<boolean>(`Boolean(${expr})`)) return;
      await new Promise((r) => setTimeout(r, 40));
    }
    throw new Error(`Timed out waiting for: ${label}`);
  }

  it("renders role badge, counts, average rating, bucketed books, and persists personal notes across reopen", async () => {
    savedNotes = {};
    await session.evaluate(`document.getElementById('open-narrator-btn').click()`);
    await waitFor(
      `document.querySelector('[data-contributor-profile-modal="narrator"] [data-contributor-summary-avg-rating]')`,
      "narrator summary loaded",
    );

    const rendered = await session.evaluate<{
      roleBadge: string;
      title: string;
      readBadge: string;
      avgBadge: string;
      hasFollowBtn: boolean;
      readTitles: string[];
      shortlistTitles: string[];
    }>(`({
      roleBadge: document.querySelector('[data-contributor-role-badge]')?.textContent?.trim() ?? '',
      title: document.getElementById('contributor-profile-modal-title')?.textContent?.trim() ?? '',
      readBadge: document.querySelector('[data-contributor-summary-read-count]')?.textContent?.trim() ?? '',
      avgBadge: document.querySelector('[data-contributor-summary-avg-rating]')?.textContent?.trim() ?? '',
      hasFollowBtn: document.querySelector('[data-author-modal-follow-toggle]') !== null,
      readTitles: Array.from(document.querySelectorAll('[data-contributor-bucket="read"] li p.font-medium')).map((el) => el.textContent?.trim() ?? ''),
      shortlistTitles: Array.from(document.querySelectorAll('[data-contributor-bucket="shortlist"] li p.font-medium')).map((el) => el.textContent?.trim() ?? ''),
    })`);

    expect(rendered.roleBadge).toBe("Narrator");
    expect(rendered.title).toBe("Moira Quirk");
    expect(rendered.readBadge).toBe("2 read");
    expect(rendered.avgBadge).toBe("4.5 ★ avg");
    expect(rendered.hasFollowBtn).toBe(false);
    expect(rendered.readTitles).toEqual(["Gideon the Ninth", "Harrow the Ninth"]);
    expect(rendered.shortlistTitles).toEqual(["Nona the Ninth"]);

    // Add and save a personal note
    await session.evaluate(`document.querySelector('[data-contributor-modal-note-edit]').click()`);
    await waitFor(`document.getElementById('contributor-modal-note-input')`, "note textarea visible");
    await session.evaluate(`(() => {
      const el = document.getElementById('contributor-modal-note-input');
      el.value = 'Distinct character voices and sharp comedic timing.';
      el.dispatchEvent(new Event('input', { bubbles: true }));
    })()`);
    await session.evaluate(`document.querySelector('[data-contributor-modal-note-save]').click()`);
    await waitFor(
      `document.querySelector('[data-contributor-modal-note-text]')?.textContent?.includes('Distinct character voices')`,
      "saved note rendered",
    );

    // Close modal and verify focus restores to opener button
    await session.evaluate(`document.querySelector('[data-contributor-modal-close]').click()`);
    await waitFor(`document.querySelector('dialog[open]') === null`, "modal closed");
    const focusedId = await session.evaluate<string>(`document.activeElement?.id ?? ''`);
    expect(focusedId).toBe("open-narrator-btn");

    // Reopen modal and verify note persists from summary endpoint
    await session.evaluate(`document.getElementById('open-narrator-btn').click()`);
    await waitFor(
      `document.querySelector('[data-contributor-modal-note-text]')?.textContent?.includes('Distinct character voices')`,
      "note persisted after reopen",
    );

    // Filter bucket action closes modal and invokes callback
    await session.evaluate(`window.__resetCalls()`);
    await session.evaluate(`document.querySelector('[data-contributor-bucket-filter="history"]').click()`);
    await waitFor(`document.querySelector('dialog[open]') === null`, "modal closed after filter");
    const bucketCalls = await session.evaluate<Array<{ target: string; name: string }>>(
      `window.__getFilterBucketCalls()`,
    );
    expect(bucketCalls).toEqual([{ target: "history", name: "Moira Quirk" }]);
  });

  it("renders translator role badge and supports clearing an existing note", async () => {
    savedNotes = {
      "translator:emily wilson": {
        note: "Crisp iambic pentameter.",
        updated_at: "2026-12-26 19:00:00",
      },
    };
    await session.evaluate(`document.getElementById('open-translator-btn').click()`);
    await waitFor(
      `document.querySelector('[data-contributor-profile-modal="translator"] [data-contributor-modal-note-text]')`,
      "translator note loaded",
    );

    const badge = await session.evaluate<string>(
      `document.querySelector('[data-contributor-role-badge]')?.textContent?.trim() ?? ''`,
    );
    expect(badge).toBe("Translator");

    await session.evaluate(`document.querySelector('[data-contributor-modal-note-edit]').click()`);
    await waitFor(`document.querySelector('[data-contributor-modal-note-clear]')`, "clear button visible");
    await session.evaluate(`document.querySelector('[data-contributor-modal-note-clear]').click()`);
    await waitFor(`document.querySelector('[data-contributor-modal-note-empty]')`, "note cleared");

    await session.evaluate(`document.querySelector('[data-contributor-modal-close]').click()`);
    await waitFor(`document.querySelector('dialog[open]') === null`, "translator modal closed");
  });
});
