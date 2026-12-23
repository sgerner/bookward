import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("BookRelationshipsControl across shortlist and reading history cards in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile:
        "src/lib/components/reader/__virtual_book_relationships_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_BookRelationshipsHost.svelte": `
          <script lang="ts">
            import BookRelationshipsControl from "./BookRelationshipsControl.svelte";
            import type {
              BookRelationshipBookRef,
              BookRelationshipRecord,
              LinkableBookOption,
            } from "#lib/book-relationships.js";

            let relationships = $state<BookRelationshipRecord[]>([]);
            const navigatedBooks: BookRelationshipBookRef[] = [];

            const availableBooks: LinkableBookOption[] = [
              {
                kind: "read",
                id: 201,
                title: "His Dark Materials Omnibus",
                author: "Philip Pullman",
                status: "read",
              },
              {
                kind: "candidate",
                id: 101,
                title: "The Golden Compass",
                author: "Philip Pullman",
                status: "saved",
              },
              {
                kind: "candidate",
                id: 102,
                title: "Lyra's Oxford",
                author: "Philip Pullman",
                status: "saved",
              },
            ];

            async function refreshRelationships() {
              const res = await fetch("/api/relationships");
              const data = await res.json();
              relationships = data.relationships ?? [];
            }

            (window as unknown as Record<string, unknown>).__relHost = {
              refreshRelationships,
              getNavigatedBooks: () =>
                navigatedBooks.map((b) => ({
                  book_type: b.book_type,
                  candidate_id: b.candidate_id,
                  read_id: b.read_id,
                  title: b.title,
                })),
            };

            $effect(() => {
              void refreshRelationships();
            });
          </script>

          <main>
            <section data-read-card="201">
              <h2>His Dark Materials Omnibus</h2>
              <BookRelationshipsControl
                target={{ kind: "read", id: 201, title: "His Dark Materials Omnibus", author: "Philip Pullman" }}
                {relationships}
                {availableBooks}
                profileHeaders={{}}
                onRelationshipsChanged={refreshRelationships}
                onNavigateToBook={(book) => navigatedBooks.push(book)}
              />
            </section>
            <section data-shortlist-card="101">
              <h2>The Golden Compass</h2>
              <BookRelationshipsControl
                target={{ kind: "candidate", id: 101, title: "The Golden Compass", author: "Philip Pullman" }}
                {relationships}
                {availableBooks}
                profileHeaders={{}}
                onRelationshipsChanged={refreshRelationships}
                onNavigateToBook={(book) => navigatedBooks.push(book)}
              />
            </section>
          </main>
        `,
        "src/lib/components/reader/__virtual_book_relationships_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_BookRelationshipsHost.svelte";

          const INVERSE: Record<string, string> = {
            contains: "contained_in",
            companion: "companion_to",
            prequel: "sequel_or_follows",
            retelling: "retold_by",
            adaptation: "adapted_by",
            references: "referenced_by",
          };

          const BOOKS: Record<string, { book_type: "read" | "candidate"; candidate_id: number | null; read_id: number | null; title: string; author: string; status: string }> = {
            "read:201": {
              book_type: "read",
              candidate_id: null,
              read_id: 201,
              title: "His Dark Materials Omnibus",
              author: "Philip Pullman",
              status: "read",
            },
            "candidate:101": {
              book_type: "candidate",
              candidate_id: 101,
              read_id: null,
              title: "The Golden Compass",
              author: "Philip Pullman",
              status: "saved",
            },
            "candidate:102": {
              book_type: "candidate",
              candidate_id: 102,
              read_id: null,
              title: "Lyra's Oxford",
              author: "Philip Pullman",
              status: "saved",
            },
          };

          let nextId = 1;
          const store: Array<Record<string, unknown>> = [];

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input.toString();
            const method = (init?.method ?? "GET").toUpperCase();

            if (url === "/api/relationships" && method === "GET") {
              return new Response(JSON.stringify({ relationships: [...store] }), {
                status: 200,
                headers: { "content-type": "application/json" },
              });
            }

            if (url === "/api/relationships" && method === "POST") {
              const body = JSON.parse(String(init?.body ?? "{}"));
              const srcKey = body.source_read_id
                ? "read:" + body.source_read_id
                : "candidate:" + body.source_candidate_id;
              const tgtKey = body.target_read_id
                ? "read:" + body.target_read_id
                : "candidate:" + body.target_candidate_id;
              const record = {
                id: nextId++,
                relationship_type: body.relationship_type,
                inverse_type: INVERSE[body.relationship_type] ?? body.relationship_type,
                note: body.note ?? "",
                created_at: "2026-04-01T00:00:00Z",
                updated_at: "2026-04-01T00:00:00Z",
                source: BOOKS[srcKey],
                target: BOOKS[tgtKey],
              };
              store.push(record);
              return new Response(JSON.stringify(record), {
                status: 201,
                headers: { "content-type": "application/json" },
              });
            }

            const deleteMatch = url.match(/^\\/api\\/relationships\\/(\\d+)$/);
            if (deleteMatch && method === "DELETE") {
              const id = Number(deleteMatch[1]);
              const idx = store.findIndex((item) => item.id === id);
              if (idx >= 0) {
                store.splice(idx, 1);
                return new Response(JSON.stringify({ deleted: true, id }), {
                  status: 200,
                  headers: { "content-type": "application/json" },
                });
              }
              return new Response(JSON.stringify({ message: "Not found" }), {
                status: 404,
                headers: { "content-type": "application/json" },
              });
            }

            return new Response(JSON.stringify({ message: "Unhandled" }), {
              status: 404,
              headers: { "content-type": "application/json" },
            });
          };

          mount(Host, { target: document.getElementById("app")! });
        `,
      },
    });

    session = await CdpBrowserSession.launch();
    await session.loadBundle(bundle);
  }, 60_000);

  afterAll(async () => {
    await session?.close();
  });

  async function waitForExpr(expr: string) {
    const ok = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 80; i++) {
        if (${expr}) return true;
        await new Promise((r) => setTimeout(r, 25));
      }
      return Boolean(${expr});
    })()`);
    expect(ok).toBe(true);
  }

  it("creates a contains link, displays automatic inverse Contained in pill, navigates, and deletes", async () => {
    // Open relationships panel on omnibus read card (read-201)
    await session.evaluate(`(() => {
      const btn = document.querySelector('[data-book-relationships-toggle="read-201"]');
      if (!btn) throw new Error("Missing toggle button for read-201");
      btn.click();
    })()`);

    // Search for The Golden Compass, select it, enter note, and submit
    await session.evaluate(`(() => {
      const search = document.querySelector('[data-book-relationship-search="read-201"]');
      if (!(search instanceof HTMLInputElement)) throw new Error("Missing search input");
      search.value = "Golden";
      search.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);

    await waitForExpr(
      `document.querySelector('[data-book-relationship-option="candidate:101"]') !== null`,
    );

    await session.evaluate(`(() => {
      const opt = document.querySelector('[data-book-relationship-option="candidate:101"]');
      if (!opt) throw new Error("Missing candidate:101 option");
      opt.click();

      const noteInput = document.querySelector('[data-book-relationship-note="read-201"]');
      if (noteInput instanceof HTMLInputElement) {
        noteInput.value = "First book in the omnibus";
        noteInput.dispatchEvent(new Event("input", { bubbles: true }));
      }

      const submit = document.querySelector('[data-book-relationship-submit="read-201"]');
      if (!submit) throw new Error("Missing submit button");
      submit.click();
    })()`);

    // Verify Contains pill on read card and automatic Contained in pill on shortlist card
    await waitForExpr(
      `document.querySelector('[data-read-card="201"] [data-relationship-display-type="contains"]') !== null && document.querySelector('[data-shortlist-card="101"] [data-relationship-display-type="contained_in"]') !== null`,
    );

    const pillTexts = await session.evaluate<{
      readPill: string;
      shortlistPill: string;
    }>(`(() => ({
      readPill: document.querySelector('[data-read-card="201"] [data-relationship-display-type="contains"]')?.textContent?.trim() ?? "",
      shortlistPill: document.querySelector('[data-shortlist-card="101"] [data-relationship-display-type="contained_in"]')?.textContent?.trim() ?? "",
    }))()`);

    expect(pillTexts.readPill).toContain("Contains:");
    expect(pillTexts.readPill).toContain("The Golden Compass");
    expect(pillTexts.shortlistPill).toContain("Contained in:");
    expect(pillTexts.shortlistPill).toContain("His Dark Materials Omnibus");

    // Click inverse pill on shortlist card to navigate to linked omnibus
    await session.evaluate(`(() => {
      const nav = document.querySelector('[data-shortlist-card="101"] [data-book-relationship-nav="1"]');
      if (!nav) throw new Error("Missing nav button on shortlist pill");
      nav.click();
    })()`);

    const navigated = await session.evaluate<Array<{ title: string; read_id: number | null }>>(
      `window.__relHost.getNavigatedBooks()`,
    );
    expect(navigated).toHaveLength(1);
    expect(navigated[0].title).toBe("His Dark Materials Omnibus");
    expect(navigated[0].read_id).toBe(201);

    // Delete the link from the shortlist card and verify both pills disappear
    await session.evaluate(`(() => {
      const del = document.querySelector('[data-shortlist-card="101"] [data-book-relationship-delete="1"]');
      if (!del) throw new Error("Missing delete button");
      del.click();
    })()`);

    await waitForExpr(
      `document.querySelector('[data-book-relationship-pill="1"]') === null`,
    );

    const remainingCount = await session.evaluate<number>(
      `document.querySelectorAll('[data-book-relationship-pill]').length`,
    );
    expect(remainingCount).toBe(0);
  });
});
