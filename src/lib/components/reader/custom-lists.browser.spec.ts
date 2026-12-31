import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("Curated personal lists picker and reorderable panel in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_custom_lists_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_CustomListsHost.svelte": `
          <script lang="ts">
            import CustomListPicker from './CustomListPicker.svelte';
            import CustomListsPanel from './CustomListsPanel.svelte';
            import { clientFetchErrorMessage, payloadErrorMessage } from '#lib/client-errors.js';
            import type { CustomListSummary } from '#lib/custom-lists.js';

            let lists = $state<CustomListSummary[]>([]);
            let listsLoading = $state(false);
            let listsError = $state('');
            let listsFetchSeq = 0;
            let selectedListId = $state<number | null>(null);
            let panelRef = $state<{ reloadDetail: (id?: number | null) => Promise<void> } | null>(null);
            const findSimilarCalls: Array<{ id: number; name: string; itemCount: number }> = [];

            async function refreshLists() {
              const seq = ++listsFetchSeq;
              listsLoading = true;
              listsError = '';
              try {
                const res = await fetch('/api/lists');
                const data = (await res.json().catch(() => ({}))) as Record<string, unknown>;
                if (seq !== listsFetchSeq) return;
                if (!res.ok) {
                  listsError = payloadErrorMessage(data, 'Custom lists could not be loaded.');
                  return;
                }
                lists = Array.isArray(data.lists) ? (data.lists as CustomListSummary[]) : [];
                listsError = '';
                if (panelRef) {
                  await panelRef.reloadDetail(selectedListId);
                }
              } catch (error) {
                if (seq !== listsFetchSeq) return;
                listsError = clientFetchErrorMessage(error, 'Custom lists could not be loaded.');
              } finally {
                if (seq === listsFetchSeq) {
                  listsLoading = false;
                }
              }
            }

            (window as unknown as Record<string, unknown>).__listsHost = {
              refreshLists,
              clearListsState: () => {
                listsFetchSeq += 1;
                lists = [];
                listsLoading = false;
                listsError = '';
                selectedListId = null;
              },
              setListsLoading: (flag: boolean) => {
                listsLoading = flag;
              },
              reloadDetail: (id?: number | null) => panelRef?.reloadDetail(id),
              getListsCount: () => lists.length,
              getListsError: () => listsError,
              getFindSimilarCalls: () => [...findSimilarCalls],
            };

            $effect(() => {
              void refreshLists();
            });
          </script>

          <main>
            <section data-shortlist-card>
              <h2>The Dispossessed</h2>
              <CustomListPicker
                target={{ kind: 'candidate', id: 101, title: 'The Dispossessed' }}
                {lists}
                profileHeaders={{}}
                onListsChanged={refreshLists}
                onOpenList={(id) => (selectedListId = id)}
              />
            </section>
            <section data-read-card>
              <h2>The Left Hand of Darkness</h2>
              <CustomListPicker
                target={{ kind: 'read', id: 202, title: 'The Left Hand of Darkness' }}
                {lists}
                profileHeaders={{}}
                onListsChanged={refreshLists}
                onOpenList={(id) => (selectedListId = id)}
              />
            </section>
            <CustomListsPanel
              bind:this={panelRef}
              {lists}
              {listsLoading}
              {listsError}
              {selectedListId}
              profileHeaders={{}}
              onSelectList={(id) => (selectedListId = id)}
              onListsChanged={refreshLists}
              onRetryLists={refreshLists}
              onFindSimilarList={(list) => findSimilarCalls.push(list)}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_custom_lists_entry.ts": `
          import '../../../routes/layout.css';
          import { mount } from 'svelte';
          import Host from './__virtual_CustomListsHost.svelte';

          let printCount = 0;
          const copiedTexts: string[] = [];
          window.print = () => {
            printCount += 1;
          };
          Object.defineProperty(navigator, 'clipboard', {
            configurable: true,
            value: {
              writeText: async (text: string) => {
                copiedTexts.push(text);
              },
            },
          });
          (window as unknown as Record<string, unknown>).__checklistHarness = {
            getPrintCount: () => printCount,
            getCopiedTexts: () => [...copiedTexts],
          };

          type MockItem = {
            id: number;
            list_id: number;
            book_type: 'read' | 'candidate';
            candidate_id: number | null;
            read_id: number | null;
            position: number;
            note: string;
            title: string;
            author: string;
            status: string;
            rating: number | null;
            read_at: string | null;
            cover_url: string;
            isbn13?: string | null;
            isbn10?: string | null;
            isbn?: string | null;
            book_format?: string | null;
            created_at: string;
            updated_at: string;
          };
          type MockList = {
            id: number;
            name: string;
            description: string;
            list_kind: 'manual' | 'smart';
            rules: Record<string, unknown> | null;
            items: MockItem[];
            created_at: string;
            updated_at: string;
          };

          let nextListId = 2;
          let nextItemId = 12;
          let failNextCreate = false;
          let failNextListsLoad: string | null = null;
          let failNextDetailLoad: string | null = null;

          const booksByCandidate: Record<number, { title: string; author: string; status: string }> = {
            101: { title: 'The Dispossessed', author: 'Ursula K. Le Guin', status: 'saved' },
          };
          const booksByRead: Record<number, { title: string; author: string; rating: number }> = {
            202: { title: 'The Left Hand of Darkness', author: 'Ursula K. Le Guin', rating: 5 },
          };

          const dbLists: MockList[] = [
            {
              id: 1,
              name: '2026 Sci-Fi',
              description: 'Cross-status sci-fi',
              list_kind: 'manual',
              rules: null,
              created_at: '2026-01-01',
              updated_at: '2026-01-01',
              items: [
                {
                  id: 10,
                  list_id: 1,
                  book_type: 'read',
                  candidate_id: null,
                  read_id: 202,
                  position: 1,
                  note: 'Finished classic',
                  title: 'The Left Hand of Darkness',
                  author: 'Ursula K. Le Guin',
                  status: 'read',
                  rating: 5,
                  read_at: '2026-01-10',
                  cover_url: '',
                  isbn13: '9780441478125',
                  isbn10: '0441478123',
                  isbn: '9780441478125',
                  book_format: 'print',
                  created_at: '2026-01-01',
                  updated_at: '2026-01-01',
                },
                {
                  id: 11,
                  list_id: 1,
                  book_type: 'candidate',
                  candidate_id: 101,
                  read_id: null,
                  position: 2,
                  note: 'Up next',
                  title: 'The Dispossessed',
                  author: 'Ursula K. Le Guin',
                  status: 'saved',
                  rating: null,
                  read_at: null,
                  cover_url: '',
                  isbn13: '9780061054884',
                  isbn10: '0061054887',
                  isbn: '9780061054884',
                  book_format: 'print',
                  created_at: '2026-01-01',
                  updated_at: '2026-01-01',
                },
              ],
            },
          ];

          function summaryFor(list: MockList) {
            return {
              id: list.id,
              name: list.name,
              description: list.description,
              list_kind: list.list_kind,
              rules: list.rules,
              item_count: list.items.length,
              members: list.list_kind === 'smart' ? [] : list.items.map((item) => ({
                id: item.id,
                candidate_id: item.candidate_id,
                read_id: item.read_id,
                position: item.position,
                note: item.note,
              })),
              created_at: list.created_at,
              updated_at: list.updated_at,
            };
          }

          (window as unknown as Record<string, unknown>).__setFailNextCreate = (flag: boolean) => {
            failNextCreate = flag;
          };
          (window as unknown as Record<string, unknown>).__setFailNextListsLoad = (message: string | null) => {
            failNextListsLoad = message;
          };
          (window as unknown as Record<string, unknown>).__setFailNextDetailLoad = (message: string | null) => {
            failNextDetailLoad = message;
          };

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === 'string' ? input : input.toString();
            const method = (init?.method ?? 'GET').toUpperCase();
            const body = init?.body ? JSON.parse(String(init.body)) : {};

            if (url === '/api/lists' && method === 'GET') {
              if (failNextListsLoad) {
                const message = failNextListsLoad;
                failNextListsLoad = null;
                return new Response(
                  JSON.stringify({ message }),
                  { status: 503, headers: { 'content-type': 'application/json' } },
                );
              }
              return new Response(
                JSON.stringify({ lists: dbLists.map(summaryFor) }),
                { status: 200, headers: { 'content-type': 'application/json' } },
              );
            }
            if (url === '/api/lists' && method === 'POST') {
              if (failNextCreate) {
                failNextCreate = false;
                return new Response(
                  JSON.stringify({ message: 'A list with that name already exists.' }),
                  { status: 400, headers: { 'content-type': 'application/json' } },
                );
              }
              const isSmart = body.list_kind === 'smart';
              const createdId = nextListId++;
              const smartItems: MockItem[] = isSmart
                ? [
                    {
                      id: 202,
                      list_id: createdId,
                      book_type: 'candidate',
                      candidate_id: 101,
                      read_id: null,
                      position: 1,
                      note: '',
                      title: 'The Dispossessed',
                      author: 'Ursula K. Le Guin',
                      status: 'saved',
                      rating: null,
                      read_at: null,
                      cover_url: '',
                      isbn13: '9780061054884',
                      isbn10: '0061054887',
                      isbn: '9780061054884',
                      book_format: 'ebook',
                      created_at: '2026-01-02',
                      updated_at: '2026-01-02',
                    },
                  ]
                : [];
              const created: MockList = {
                id: createdId,
                name: String(body.name ?? '').trim(),
                description: String(body.description ?? '').trim(),
                list_kind: isSmart ? 'smart' : 'manual',
                rules: isSmart ? (body.rules ?? null) : null,
                items: smartItems,
                created_at: '2026-01-02',
                updated_at: '2026-01-02',
              };
              dbLists.push(created);
              return new Response(JSON.stringify({ ...created, item_count: created.items.length }), {
                status: 201,
                headers: { 'content-type': 'application/json' },
              });
            }

            const detailMatch = url.match(/^\\/api\\/lists\\/(\\d+)$/);
            if (detailMatch) {
              const listId = Number(detailMatch[1]);
              const list = dbLists.find((l) => l.id === listId);
              if (!list) {
                return new Response(JSON.stringify({ message: 'Not found' }), { status: 404 });
              }
              if (method === 'GET') {
                if (failNextDetailLoad) {
                  const message = failNextDetailLoad;
                  failNextDetailLoad = null;
                  return new Response(
                    JSON.stringify({ message }),
                    { status: 503, headers: { 'content-type': 'application/json' } },
                  );
                }
                return new Response(
                  JSON.stringify({ ...list, item_count: list.items.length }),
                  { status: 200, headers: { 'content-type': 'application/json' } },
                );
              }
              if (method === 'PUT') {
                if (typeof body.name === 'string') list.name = body.name.trim();
                if (typeof body.description === 'string') list.description = body.description.trim();
                if (list.list_kind === 'smart' && body.rules && typeof body.rules === 'object') {
                  list.rules = body.rules;
                }
                return new Response(
                  JSON.stringify({ ...list, item_count: list.items.length }),
                  { status: 200, headers: { 'content-type': 'application/json' } },
                );
              }
              if (method === 'DELETE') {
                const idx = dbLists.findIndex((l) => l.id === listId);
                dbLists.splice(idx, 1);
                return new Response(JSON.stringify({ deleted: true, id: listId }), { status: 200 });
              }
            }

            const addItemMatch = url.match(/^\\/api\\/lists\\/(\\d+)\\/items$/);
            if (addItemMatch && method === 'POST') {
              const list = dbLists.find((l) => l.id === Number(addItemMatch[1]));
              if (!list) return new Response(JSON.stringify({ message: 'Not found' }), { status: 404 });
              const isRead = body.read_id != null;
              const book = isRead ? booksByRead[body.read_id] : booksByCandidate[body.candidate_id];
              const newItem: MockItem = {
                id: nextItemId++,
                list_id: list.id,
                book_type: isRead ? 'read' : 'candidate',
                candidate_id: isRead ? null : Number(body.candidate_id),
                read_id: isRead ? Number(body.read_id) : null,
                position: list.items.length + 1,
                note: String(body.note ?? ''),
                title: book?.title ?? 'Book',
                author: book?.author ?? 'Author',
                status: isRead ? 'read' : (book?.status ?? 'saved'),
                rating: isRead ? (book?.rating ?? null) : null,
                read_at: isRead ? '2026-01-10' : null,
                cover_url: '',
                created_at: '2026-01-02',
                updated_at: '2026-01-02',
              };
              list.items.push(newItem);
              return new Response(
                JSON.stringify({ item: newItem, list: { ...list, item_count: list.items.length } }),
                { status: 201, headers: { 'content-type': 'application/json' } },
              );
            }

            const posMatch = url.match(/^\\/api\\/lists\\/(\\d+)\\/items\\/(\\d+)\\/position$/);
            if (posMatch && method === 'PUT') {
              const list = dbLists.find((l) => l.id === Number(posMatch[1]));
              const itemId = Number(posMatch[2]);
              if (!list) return new Response(JSON.stringify({ message: 'Not found' }), { status: 404 });
              const idx = list.items.findIndex((i) => i.id === itemId);
              if (idx === -1) return new Response(JSON.stringify({ message: 'Not found' }), { status: 404 });
              const [moved] = list.items.splice(idx, 1);
              const clamped = Math.max(1, Math.min(Number(body.position), list.items.length + 1));
              list.items.splice(clamped - 1, 0, moved);
              list.items.forEach((item, i) => (item.position = i + 1));
              return new Response(
                JSON.stringify({
                  id: itemId,
                  list_id: list.id,
                  position: clamped,
                  positions: list.items.map((i) => ({ id: i.id, position: i.position })),
                }),
                { status: 200, headers: { 'content-type': 'application/json' } },
              );
            }

            const itemMatch = url.match(/^\\/api\\/lists\\/(\\d+)\\/items\\/(\\d+)$/);
            if (itemMatch) {
              const list = dbLists.find((l) => l.id === Number(itemMatch[1]));
              const itemId = Number(itemMatch[2]);
              if (!list) return new Response(JSON.stringify({ message: 'Not found' }), { status: 404 });
              if (method === 'PUT') {
                const item = list.items.find((i) => i.id === itemId);
                if (!item) return new Response(JSON.stringify({ message: 'Not found' }), { status: 404 });
                if (typeof body.note === 'string') item.note = body.note;
                return new Response(
                  JSON.stringify({ item, list: { ...list, item_count: list.items.length } }),
                  { status: 200, headers: { 'content-type': 'application/json' } },
                );
              }
              if (method === 'DELETE') {
                list.items = list.items.filter((i) => i.id !== itemId);
                list.items.forEach((item, i) => (item.position = i + 1));
                return new Response(
                  JSON.stringify({
                    deleted: true,
                    id: itemId,
                    list_id: list.id,
                    positions: list.items.map((i) => ({ id: i.id, position: i.position })),
                  }),
                  { status: 200, headers: { 'content-type': 'application/json' } },
                );
              }
            }

            return new Response(JSON.stringify({ message: 'Unhandled' }), { status: 404 });
          };

          mount(Host, { target: document.getElementById('app')! });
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

  it("supports keyboard-accessible reordering, Add to list on Shortlist and Reading History cards, and error handling", async () => {
    // Wait for initial list detail to render
    await waitForExpr(
      `document.querySelectorAll('[data-custom-list-item]').length === 2`,
    );

    // 1. Verify initial order: Read book (#1) then Shortlist book (#2)
    const initialTitles = await session.evaluate<string[]>(`
      Array.from(document.querySelectorAll('[data-custom-list-item] p.font-semibold'))
        .map((el) => el.textContent?.trim() ?? '')
    `);
    expect(initialTitles).toEqual([
      "The Left Hand of Darkness",
      "The Dispossessed",
    ]);

    // 2. Reorder via move-to-top button on item 11 ("The Dispossessed") while selectedListId is still null
    await session.evaluate(`
      document.querySelector('[data-list-move-top="11"]').click()
    `);
    await waitForExpr(
      `document.querySelector('[data-custom-list-item] p.font-semibold')?.textContent?.trim() === 'The Dispossessed' && Boolean(document.querySelector('[data-list-position-input="11"]:not([readonly])'))`,
    );
    const afterTopReorder = await session.evaluate<{
      hasDetail: boolean;
      itemCount: number;
      activeElementPositionInput: string | null;
      activeElementTag: string;
    }>(`(() => ({
      hasDetail: Boolean(document.querySelector('[data-custom-list-detail="1"]')),
      itemCount: document.querySelectorAll('[data-custom-list-item]').length,
      activeElementPositionInput: document.activeElement?.getAttribute('data-list-position-input') ?? null,
      activeElementTag: document.activeElement?.tagName ?? '',
    }))()`);
    expect(afterTopReorder.hasDetail).toBe(true);
    expect(afterTopReorder.itemCount).toBe(2);
    expect(afterTopReorder.activeElementPositionInput).toBe("11");
    expect(afterTopReorder.activeElementTag).not.toBe("BODY");

    // 3. Reorder via keyboard position input ("#2" + Enter) on item 11 while selectedListId is still null
    await session.evaluate(`
      (() => {
        const input = document.querySelector('[data-list-position-input="11"]');
        input.focus();
        input.value = '2';
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
      })()
    `);
    await waitForExpr(
      `document.querySelector('[data-custom-list-item] p.font-semibold')?.textContent?.trim() === 'The Left Hand of Darkness' && Boolean(document.querySelector('[data-list-position-input="11"]:not([readonly])'))`,
    );
    const afterInputReorder = await session.evaluate<{
      hasDetail: boolean;
      itemCount: number;
      activeElementPositionInput: string | null;
      activeElementTag: string;
    }>(`(() => ({
      hasDetail: Boolean(document.querySelector('[data-custom-list-detail="1"]')),
      itemCount: document.querySelectorAll('[data-custom-list-item]').length,
      activeElementPositionInput: document.activeElement?.getAttribute('data-list-position-input') ?? null,
      activeElementTag: document.activeElement?.tagName ?? '',
    }))()`);
    expect(afterInputReorder.hasDetail).toBe(true);
    expect(afterInputReorder.itemCount).toBe(2);
    expect(afterInputReorder.activeElementPositionInput).toBe("11");
    expect(afterInputReorder.activeElementTag).not.toBe("BODY");

    // 3b. Rename the default first list while selectedListId is still null and verify detail stays visible
    await session.evaluate(`
      document.querySelector('[data-custom-list-edit-button]').click()
    `);
    await waitForExpr(
      `Boolean(document.querySelector('[data-custom-list-edit-name]'))`,
    );
    await session.evaluate(`
      (() => {
        const nameInput = document.querySelector('[data-custom-list-edit-name]');
        nameInput.value = '2026 Sci-Fi Classics';
        nameInput.dispatchEvent(new Event('input', { bubbles: true }));
        document.querySelector('[data-custom-list-edit-save]').click();
      })()
    `);
    await waitForExpr(
      `document.querySelector('[data-custom-list-detail="1"] h3')?.textContent?.trim() === '2026 Sci-Fi Classics' && document.querySelectorAll('[data-custom-list-item]').length === 2`,
    );

    // 3c. Edit an item note on the default first list while selectedListId is still null and verify detail stays visible
    await session.evaluate(`
      document.querySelector('[data-list-item-edit-note="10"]').click()
    `);
    await waitForExpr(
      `Boolean(document.querySelector('[data-list-item-note-input="10"]'))`,
    );
    await session.evaluate(`
      (() => {
        const noteInput = document.querySelector('[data-list-item-note-input="10"]');
        noteInput.value = 'Re-read annually';
        noteInput.dispatchEvent(new Event('input', { bubbles: true }));
        document.querySelector('[data-list-item-note-save="10"]').click();
      })()
    `);
    await waitForExpr(
      `document.querySelector('[data-list-item-note="10"]')?.textContent?.trim() === 'Re-read annually' && document.querySelectorAll('[data-custom-list-item]').length === 2`,
    );

    // 4. Open "Add to list" picker on Shortlist card, trigger error handling on duplicate list name
    await session.evaluate(`
      document.querySelector('[data-add-to-list-trigger="candidate-101"]').click()
    `);
    await waitForExpr(
      `Boolean(document.querySelector('[data-custom-list-picker-panel="candidate-101"]'))`,
    );
    await session.evaluate(`
      (() => {
        window.__setFailNextCreate(true);
        document.querySelector('[data-custom-list-picker-panel="candidate-101"] [data-picker-new-list-toggle]').click();
      })()
    `);
    await waitForExpr(
      `Boolean(document.querySelector('[data-picker-create-list-form]'))`,
    );
    await session.evaluate(`
      (() => {
        const nameInput = document.querySelector('[data-picker-new-list-name]');
        nameInput.value = '2026 Sci-Fi';
        nameInput.dispatchEvent(new Event('input', { bubbles: true }));
        document.querySelector('[data-picker-create-list-submit]').click();
      })()
    `);
    await waitForExpr(
      `Boolean(document.querySelector('[data-custom-list-picker-error]')?.textContent?.includes('already exists'))`,
    );

    // 5. Create a brand new list inline from the Reading History card picker with a personal note
    await session.evaluate(`
      document.querySelector('[data-add-to-list-trigger="read-202"]').click()
    `);
    await waitForExpr(
      `Boolean(document.querySelector('[data-custom-list-picker-panel="read-202"]'))`,
    );
    await session.evaluate(`
      document.querySelector('[data-custom-list-picker-panel="read-202"] [data-picker-new-list-toggle]').click()
    `);
    await waitForExpr(
      `Boolean(document.querySelector('[data-custom-list-picker-panel="read-202"] [data-picker-new-list-name]'))`,
    );
    await session.evaluate(`
      (() => {
        const panel = document.querySelector('[data-custom-list-picker-panel="read-202"]');
        const nameInput = panel.querySelector('[data-picker-new-list-name]');
        const noteInput = panel.querySelector('[data-picker-new-list-note]');
        nameInput.value = 'Winter Favorites';
        nameInput.dispatchEvent(new Event('input', { bubbles: true }));
        noteInput.value = 'Best winter reread';
        noteInput.dispatchEvent(new Event('input', { bubbles: true }));
        panel.querySelector('[data-picker-create-list-submit]').click();
      })()
    `);
    await waitForExpr(
      `document.querySelectorAll('[data-custom-list-tab]').length === 2`,
    );

    const tabNames = await session.evaluate<string[]>(`
      Array.from(document.querySelectorAll('[data-custom-list-tab]'))
        .map((el) => el.textContent?.trim() ?? '')
    `);
    expect(tabNames.some((t) => t.includes("Winter Favorites"))).toBe(true);

    // 5b. Verify Find similar button is enabled on non-empty list and invokes callback,
    // and disabled on an empty list.
    const findSimilarEnabled = await session.evaluate<{
      exists: boolean;
      disabled: boolean;
    }>(`(() => {
      const btn = document.querySelector('[data-custom-list-find-similar-button]');
      return {
        exists: Boolean(btn),
        disabled: Boolean(btn?.hasAttribute('disabled')),
      };
    })()`);
    expect(findSimilarEnabled).toEqual({ exists: true, disabled: false });

    await session.evaluate(`
      document.querySelector('[data-custom-list-find-similar-button]').click()
    `);
    const findSimilarCalls = await session.evaluate<
      Array<{ id: number; name: string; itemCount: number }>
    >(`window.__listsHost.getFindSimilarCalls()`);
    expect(findSimilarCalls).toEqual([
      { id: 1, name: "2026 Sci-Fi Classics", itemCount: 2 },
    ]);

    // 5c. Copy checklist copies clean Markdown without personal notes by default, and announces via StatusRegion
    await session.evaluate(`
      document.querySelector('[data-custom-list-copy-checklist-btn]').click()
    `);
    await waitForExpr(
      `window.__checklistHarness.getCopiedTexts().length === 1 && (document.querySelector('[data-custom-lists-panel] [role="status"]')?.textContent ?? '').includes('Copied 2 books')`,
    );
    const copiedDefault = await session.evaluate<{
      text: string;
      statusText: string;
    }>(`(() => ({
      text: window.__checklistHarness.getCopiedTexts()[0] ?? '',
      statusText: document.querySelector('[data-custom-lists-panel] [role="status"]')?.textContent ?? '',
    }))()`);
    expect(copiedDefault.text).toContain("# 2026 Sci-Fi Classics");
    expect(copiedDefault.text).toContain(
      "- [ ] The Dispossessed - Ursula K. Le Guin (9780061054884) [Print]",
    );
    expect(copiedDefault.text).toContain(
      "- [ ] The Left Hand of Darkness - Ursula K. Le Guin (9780441478125) [Print]",
    );
    expect(copiedDefault.text).not.toContain("Updated note for Le Guin");
    expect(copiedDefault.text).not.toContain("5★");
    expect(copiedDefault.statusText).toContain("Copied 2 books as a Markdown checklist.");

    // 5d. Print checklist activates print isolation under @media print, hides non-checklist UI, and clears on afterprint
    await session.evaluate(`
      document.querySelector('[data-custom-list-print-checklist-btn]').click()
    `);
    await waitForExpr(
      `window.__checklistHarness.getPrintCount() === 1 && document.querySelector('[data-print-checklist-sheet]')?.getAttribute('data-print-checklist-active') === 'true'`,
    );

    await session.send("Emulation.setEmulatedMedia", { media: "print" });
    const printCheck = await session.evaluate<{
      sheetDisplay: string;
      shortlistCardDisplay: string;
      listControlsDisplay: string;
      rowCount: number;
      rowBreakInside: string;
      sheetText: string;
      noteCount: number;
    }>(`(() => {
      const sheet = document.querySelector('[data-print-checklist-sheet]');
      const shortlistCard = document.querySelector('[data-shortlist-card]');
      const listItems = document.querySelector('[data-custom-list-items]');
      const rows = Array.from(document.querySelectorAll('[data-print-checklist-row]'));
      return {
        sheetDisplay: sheet ? getComputedStyle(sheet).display : 'missing',
        shortlistCardDisplay: shortlistCard ? getComputedStyle(shortlistCard).display : 'missing',
        listControlsDisplay: listItems ? getComputedStyle(listItems).display : 'missing',
        rowCount: rows.length,
        rowBreakInside: rows[0] ? getComputedStyle(rows[0]).breakInside : 'missing',
        sheetText: sheet?.textContent ?? '',
        noteCount: document.querySelectorAll('[data-print-checklist-note]').length,
      };
    })()`);
    expect(printCheck.sheetDisplay).toBe("block");
    expect(printCheck.shortlistCardDisplay).toBe("none");
    expect(printCheck.listControlsDisplay).toBe("none");
    expect(printCheck.rowCount).toBe(2);
    expect(printCheck.rowBreakInside).toBe("avoid");
    expect(printCheck.sheetText).toContain("9780061054884");
    expect(printCheck.sheetText).toContain("9780441478125");
    expect(printCheck.noteCount).toBe(0);

    await session.evaluate(`window.dispatchEvent(new Event('afterprint'))`);
    await waitForExpr(
      `document.querySelector('[data-print-checklist-sheet]')?.getAttribute('data-print-checklist-active') === 'false'`,
    );
    await session.send("Emulation.setEmulatedMedia", { media: "screen" });

    // Opt-in personal notes toggle includes notes in checklist sheet
    await session.evaluate(`
      document.querySelector('[data-custom-list-checklist-include-notes]').click()
    `);
    await waitForExpr(
      `document.querySelectorAll('[data-print-checklist-note]').length > 0`,
    );

    // Switch to Winter Favorites, remove its single item so it is empty, and verify Find similar, Print checklist, and Copy checklist are disabled
    await session.evaluate(`(() => {
      const tabs = Array.from(document.querySelectorAll('[data-custom-list-tab]'));
      const winterTab = tabs.find((el) => el.textContent?.includes('Winter Favorites'));
      winterTab?.click();
    })()`);
    await waitForExpr(
      `document.querySelectorAll('[data-custom-list-item]').length === 1`,
    );
    await session.evaluate(`
      document.querySelector('[data-custom-list-item] [data-list-item-remove]').click()
    `);
    await waitForExpr(
      `document.querySelectorAll('[data-custom-list-item]').length === 0 && document.querySelector('[data-custom-list-find-similar-button]')?.hasAttribute('disabled') === true && document.querySelector('[data-custom-list-print-checklist-btn]')?.hasAttribute('disabled') === true && document.querySelector('[data-custom-list-copy-checklist-btn]')?.hasAttribute('disabled') === true`,
    );

    // 6. Delete remaining lists until none remain and verify detail clears cleanly
    await session.evaluate(`
      document.querySelector('[data-custom-list-delete-button]').click()
    `);
    await waitForExpr(
      `Boolean(document.querySelector('[data-custom-list-delete-confirm]'))`,
    );
    await session.evaluate(`
      document.querySelector('[data-custom-list-delete-confirm]').click()
    `);
    await waitForExpr(
      `document.querySelectorAll('[data-custom-list-tab]').length === 1 && Boolean(document.querySelector('[data-custom-list-detail]'))`,
    );

    await session.evaluate(`
      document.querySelector('[data-custom-list-delete-button]').click()
    `);
    await waitForExpr(
      `Boolean(document.querySelector('[data-custom-list-delete-confirm]'))`,
    );
    await session.evaluate(`
      document.querySelector('[data-custom-list-delete-confirm]').click()
    `);
    await waitForExpr(
      `document.querySelectorAll('[data-custom-list-tab]').length === 0 && !document.querySelector('[data-custom-list-detail]')`,
    );

    const emptyState = await session.evaluate<{
      hasDetail: boolean;
      hasError: boolean;
      showsEmptyPrompt: boolean;
    }>(`(() => ({
      hasDetail: Boolean(document.querySelector('[data-custom-list-detail]')),
      hasError: Boolean(document.querySelector('[data-custom-lists-panel] [role="alert"]')),
      showsEmptyPrompt: Boolean(document.querySelector('[data-custom-lists-panel]')?.textContent?.includes('Create your first curated list')),
    }))()`);
    expect(emptyState).toEqual({
      hasDetail: false,
      hasError: false,
      showsEmptyPrompt: true,
    });

    // 7. Create a Smart list via the Manual/Smart toggle, verify rule summary, hidden manual controls, Edit rules, and CustomListPicker exclusion
    await session.evaluate(`
      document.querySelector('[data-custom-lists-new-button]').click()
    `);
    await waitForExpr(
      `Boolean(document.querySelector('[data-custom-list-kind-smart]'))`,
    );
    await session.evaluate(`
      document.querySelector('[data-custom-list-kind-smart]').click()
    `);
    await waitForExpr(
      `Boolean(document.querySelector('[data-custom-list-create-rules]'))`,
    );

    await session.evaluate(`(() => {
      const setVal = (sel, val) => {
        const el = document.querySelector(sel);
        el.value = val;
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
      };
      setVal('[data-custom-list-create-name]', 'Unread Owned Ebooks');
      setVal('[data-custom-list-create-description]', 'Owned ebooks waiting on my shortlist');
      setVal('[data-custom-list-rule-scope]', 'shortlist');
      setVal('[data-custom-list-rule-format]', 'ebook');
      setVal('[data-custom-list-rule-include-tags]', 'sci-fi, essays');
      setVal('[data-custom-list-rule-sort]', 'score_high');
      const ownedBox = document.querySelector('[data-custom-list-rule-owned]');
      if (!ownedBox.checked) ownedBox.click();
      document.querySelector('[data-custom-list-create-submit]').click();
    })()`);

    await waitForExpr(
      `Boolean(document.querySelector('[data-custom-list-rule-summary]')) && document.querySelectorAll('[data-custom-list-item]').length === 1`,
    );

    const smartView = await session.evaluate<{
      tabHasSmartBadge: boolean;
      detailHasSmartBadge: boolean;
      summaryText: string;
      editBtnText: string;
      reorderBars: number;
      noteButtons: number;
      removeButtons: number;
      hasCiteButton: boolean;
      hasExportToolbar: boolean;
    }>(`(() => ({
      tabHasSmartBadge: Boolean(document.querySelector('[data-custom-list-tab] [data-custom-list-smart-badge]')),
      detailHasSmartBadge: Boolean(document.querySelector('[data-custom-list-detail-smart-badge]')),
      summaryText: document.querySelector('[data-custom-list-rule-summary]')?.textContent ?? '',
      editBtnText: document.querySelector('[data-custom-list-edit-button]')?.textContent?.trim() ?? '',
      reorderBars: document.querySelectorAll('[data-list-reorder-bar]').length,
      noteButtons: document.querySelectorAll('[data-list-item-edit-note]').length,
      removeButtons: document.querySelectorAll('[data-list-item-remove]').length,
      hasCiteButton: Boolean(document.querySelector('[data-custom-list-item] button')),
      hasExportToolbar: Boolean(document.querySelector('[data-custom-list-print-checklist-btn]') && document.querySelector('[data-custom-list-copy-bibliography-btn]') && document.querySelector('[data-custom-list-find-similar-button]')),
    }))()`);
    expect(smartView.tabHasSmartBadge).toBe(true);
    expect(smartView.detailHasSmartBadge).toBe(true);
    expect(smartView.summaryText).toContain("Scope: Shortlist");
    expect(smartView.summaryText).toContain("Format: Ebook");
    expect(smartView.summaryText).toContain("Owned only");
    expect(smartView.summaryText).toContain("Tags: sci-fi, essays");
    expect(smartView.summaryText).toContain("Sort: Highest score");
    expect(smartView.summaryText).toContain("Updates automatically");
    expect(smartView.editBtnText).toBe("Edit rules");
    expect(smartView.reorderBars).toBe(0);
    expect(smartView.noteButtons).toBe(0);
    expect(smartView.removeButtons).toBe(0);
    expect(smartView.hasCiteButton).toBe(true);
    expect(smartView.hasExportToolbar).toBe(true);

    // Edit smart rules inline and save
    await session.evaluate(`
      document.querySelector('[data-custom-list-edit-button]').click()
    `);
    await waitForExpr(
      `Boolean(document.querySelector('[data-custom-list-edit-rules]'))`,
    );
    // Shortlist books have no rating, so the form refuses that combination
    await session.evaluate(`(() => {
      const sel = document.querySelector('[data-custom-list-edit-rule-min-rating]');
      sel.value = '4';
      sel.dispatchEvent(new Event('change', { bubbles: true }));
      document.querySelector('[data-custom-list-edit-save]').click();
    })()`);
    await waitForExpr(
      `(document.querySelector('[data-custom-lists-panel] [role="alert"]')?.textContent ?? '').includes('Shortlist books have no rating')`,
    );
    await session.evaluate(`(() => {
      const rating = document.querySelector('[data-custom-list-edit-rule-min-rating]');
      rating.value = '';
      rating.dispatchEvent(new Event('change', { bubbles: true }));
    })()`);
    await session.evaluate(`(() => {
      const sel = document.querySelector('[data-custom-list-edit-rule-scope]');
      sel.value = 'all';
      sel.dispatchEvent(new Event('change', { bubbles: true }));
      document.querySelector('[data-custom-list-edit-save]').click();
    })()`);
    await waitForExpr(
      `!document.querySelector('[data-custom-list-edit-form]') && (document.querySelector('[data-custom-list-rule-summary]')?.textContent ?? '').includes('Scope: All books')`,
    );

    // Verify CustomListPicker excludes smart lists from manual addition targets
    await session.evaluate(`(() => {
      if (!document.querySelector('[data-custom-list-picker-panel="candidate-101"]')) {
        document.querySelector('[data-add-to-list-trigger="candidate-101"]').click();
      }
    })()`);
    await waitForExpr(
      `Boolean(document.querySelector('[data-custom-list-picker-panel="candidate-101"]'))`,
    );
    const pickerState = await session.evaluate<{
      rowCount: number;
      panelText: string;
    }>(`(() => {
      const panel = document.querySelector('[data-custom-list-picker-panel="candidate-101"]');
      return {
        rowCount: panel ? panel.querySelectorAll('[data-picker-list-row]').length : -1,
        panelText: panel?.textContent ?? '',
      };
    })()`);
    expect(pickerState.rowCount).toBe(0);
    expect(pickerState.panelText).not.toContain("Unread Owned Ebooks");
    expect(pickerState.panelText).toContain("No manual lists yet");
  });

  it("surfaces list index loading/error states and retries failed list and detail loads", async () => {
    const waitForExpr = async (expr: string, timeoutMs = 4000) => {
      const deadline = Date.now() + timeoutMs;
      while (Date.now() < deadline) {
        if (await session.evaluate<boolean>(`Boolean(${expr})`)) return;
        await new Promise((resolve) => setTimeout(resolve, 25));
      }
      throw new Error(`Timed out waiting for: ${expr}`);
    };

    // 1. Loading state with empty lists hides the first-list onboarding prompt
    await session.evaluate(`(() => {
      window.__listsHost.clearListsState();
      window.__listsHost.setListsLoading(true);
    })()`);
    await waitForExpr(`Boolean(document.querySelector('[data-custom-lists-loading]'))`);
    const loadingState = await session.evaluate<{
      loadingText: string;
      panelText: string;
    }>(`(() => ({
      loadingText: document.querySelector('[data-custom-lists-loading]')?.textContent?.trim() ?? '',
      panelText: document.querySelector('[data-custom-lists-panel]')?.textContent ?? '',
    }))()`);
    expect(loadingState.loadingText).toContain("Loading personal lists");
    expect(loadingState.panelText).not.toContain("Create your first curated list");

    // 2. Failed GET /api/lists with empty lists shows alert + Retry instead of onboarding prompt
    await session.evaluate(`(() => {
      window.__listsHost.clearListsState();
      window.__setFailNextListsLoad('Lists service temporarily unavailable.');
      void window.__listsHost.refreshLists();
    })()`);
    await waitForExpr(
      `Boolean(document.querySelector('[data-custom-lists-load-error]') && document.querySelector('[data-custom-lists-retry]'))`,
    );
    const emptyErrorState = await session.evaluate<{
      role: string | null;
      alertText: string;
      panelText: string;
      retryLabel: string;
    }>(`(() => {
      const alert = document.querySelector('[data-custom-lists-load-error]');
      const retry = document.querySelector('[data-custom-lists-retry]');
      return {
        role: alert?.getAttribute('role') ?? null,
        alertText: alert?.textContent?.trim() ?? '',
        panelText: document.querySelector('[data-custom-lists-panel]')?.textContent ?? '',
        retryLabel: retry?.textContent?.trim() ?? '',
      };
    })()`);
    expect(emptyErrorState.role).toBe("alert");
    expect(emptyErrorState.alertText).toContain("Lists service temporarily unavailable.");
    expect(emptyErrorState.retryLabel).toBe("Retry");
    expect(emptyErrorState.panelText).not.toContain("Create your first curated list");

    // Clicking Retry loads the lists and clears the error
    await session.evaluate(`
      (() => { const button = document.querySelector('[data-custom-lists-retry]'); button.focus(); button.click(); })();
    `);
    await waitForExpr(
      `!document.querySelector('[data-custom-lists-load-error]') && document.querySelectorAll('[data-custom-list-tab]').length > 0 && Boolean(document.querySelector('[data-custom-list-detail]'))`,
    );
    await waitForExpr(
      `document.querySelector('[data-custom-lists-panel]').contains(document.activeElement)`,
    );

    // 3. Failed GET /api/lists when cached lists exist keeps tabs visible with retry banner
    await session.evaluate(`(() => {
      window.__setFailNextListsLoad('Background list refresh failed.');
      void window.__listsHost.refreshLists();
    })()`);
    await waitForExpr(
      `Boolean(document.querySelector('[data-custom-lists-load-error]') && document.querySelectorAll('[data-custom-list-tab]').length > 0)`,
    );
    const cachedErrorState = await session.evaluate<{
      alertText: string;
      tabCount: number;
      hasRetry: boolean;
    }>(`(() => ({
      alertText: document.querySelector('[data-custom-lists-load-error]')?.textContent?.trim() ?? '',
      tabCount: document.querySelectorAll('[data-custom-list-tab]').length,
      hasRetry: Boolean(document.querySelector('[data-custom-lists-retry]')),
    }))()`);
    expect(cachedErrorState.alertText).toContain("Background list refresh failed.");
    expect(cachedErrorState.tabCount).toBeGreaterThan(0);
    expect(cachedErrorState.hasRetry).toBe(true);

    // Clicking Retry clears the banner
    await session.evaluate(`
      (() => { const button = document.querySelector('[data-custom-lists-retry]'); button.focus(); button.click(); })();
    `);
    await waitForExpr(`!document.querySelector('[data-custom-lists-load-error]')`);
    await waitForExpr(
      `document.querySelector('[data-custom-lists-panel]').contains(document.activeElement)`,
    );

    // 4. Failed GET /api/lists/{id} shows detail error with Retry button, and clicking Retry recovers
    await session.evaluate(`(() => {
      window.__setFailNextDetailLoad('List details timed out.');
      void window.__listsHost.reloadDetail();
    })()`);
    await waitForExpr(
      `Boolean(document.querySelector('[data-custom-list-detail-error]') && document.querySelector('[data-custom-list-detail-retry]'))`,
    );
    const detailErrorState = await session.evaluate<{
      role: string | null;
      alertText: string;
      retryLabel: string;
    }>(`(() => {
      const alert = document.querySelector('[data-custom-list-detail-error]');
      const retry = document.querySelector('[data-custom-list-detail-retry]');
      return {
        role: alert?.getAttribute('role') ?? null,
        alertText: alert?.textContent?.trim() ?? '',
        retryLabel: retry?.textContent?.trim() ?? '',
      };
    })()`);
    expect(detailErrorState.role).toBe("alert");
    expect(detailErrorState.alertText).toContain("List details timed out.");
    expect(detailErrorState.retryLabel).toBe("Retry");

    await session.evaluate(`
      (() => { const button = document.querySelector('[data-custom-list-detail-retry]'); button.focus(); button.click(); })();
    `);
    await waitForExpr(
      `!document.querySelector('[data-custom-list-detail-error]') && Boolean(document.querySelector('[data-custom-list-detail]')) && document.querySelectorAll('[data-custom-list-item]').length > 0`,
    );
    await waitForExpr(
      `document.querySelector('[data-custom-lists-panel]').contains(document.activeElement)`,
    );
  });
});

describe("CustomListPicker inside ModalDialog layered Escape and focus restoration in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_custom_list_picker_modal_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_CustomListPickerModalHost.svelte": `
          <script lang="ts">
            import ModalDialog from "../ModalDialog.svelte";
            import CustomListPicker from "./CustomListPicker.svelte";
            import type { CustomListSummary } from "#lib/custom-lists.js";

            let modalOpen = $state(false);
            let lists = $state<CustomListSummary[]>([
              {
                id: 1,
                name: "2026 Sci-Fi",
                description: "Cross-status sci-fi",
                list_kind: "manual",
                rules: null,
                item_count: 1,
                members: [
                  {
                    id: 11,
                    candidate_id: 101,
                    read_id: null,
                    position: 1,
                    note: "Up next",
                  },
                ],
                created_at: "2026-01-01",
                updated_at: "2026-01-01",
              },
            ]);

            (window as unknown as Record<string, unknown>).__pickerModalHost = {
              openModal: () => {
                modalOpen = true;
              },
              isModalOpen: () => modalOpen,
            };
          </script>

          <button
            type="button"
            data-open-picker-modal
            onclick={() => {
              modalOpen = true;
            }}
          >
            Open book modal
          </button>

          <ModalDialog
            open={modalOpen}
            ariaLabel="Book details for The Dispossessed"
            onClose={() => {
              modalOpen = false;
            }}
          >
            <div data-picker-modal-content>
              <h2>The Dispossessed</h2>
              <CustomListPicker
                target={{ kind: "candidate", id: 101, title: "The Dispossessed" }}
                {lists}
                profileHeaders={{}}
                onListsChanged={async () => {}}
              />
            </div>
          </ModalDialog>
        `,
        "src/lib/components/reader/__virtual_custom_list_picker_modal_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_CustomListPickerModalHost.svelte";

          let holdNextNoteSave = false;
          let releasePendingNoteSave: (() => void) | null = null;

          (window as unknown as Record<string, unknown>).__pickerFetchControl = {
            holdNextNoteSave: () => {
              holdNextNoteSave = true;
            },
            releaseNoteSave: () => {
              const fn = releasePendingNoteSave;
              releasePendingNoteSave = null;
              fn?.();
            },
          };

          window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
            const url = typeof input === "string" ? input : input.toString();
            const method = (init?.method ?? "GET").toUpperCase();
            if (url === "/api/lists/1/items/11" && method === "PUT") {
              if (holdNextNoteSave) {
                holdNextNoteSave = false;
                await new Promise<void>((resolve) => {
                  releasePendingNoteSave = resolve;
                });
              }
              return new Response(
                JSON.stringify({ ok: true }),
                { status: 200, headers: { "content-type": "application/json" } },
              );
            }
            return new Response(
              JSON.stringify({ message: "Unhandled" }),
              { status: 404, headers: { "content-type": "application/json" } },
            );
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

  it("closes innermost subforms first on Escape, restores focus, blocks Escape while busy, and lets Escape dismiss the modal when closed", async () => {
    // Open modal
    await session.evaluate(`document.querySelector('[data-open-picker-modal]').click()`);
    await waitForExpr(`Boolean(document.querySelector('dialog[open] [data-add-to-list-trigger="candidate-101"]'))`);

    // 1. Open picker with focus on trigger -> Escape closes picker only
    await session.evaluate(`(() => {
      const trigger = document.querySelector('[data-add-to-list-trigger="candidate-101"]');
      trigger.focus();
      trigger.click();
    })()`);
    await waitForExpr(`Boolean(document.querySelector('[data-custom-list-picker-panel="candidate-101"]'))`);

    await session.pressKey("Escape");
    await waitForExpr(`!document.querySelector('[data-custom-list-picker-panel="candidate-101"]')`);

    const afterImmediateEscape = await session.evaluate<{
      modalOpen: boolean;
      activeTrigger: string | null;
    }>(`(() => ({
      modalOpen: Boolean(document.querySelector('dialog[open]')),
      activeTrigger: document.activeElement?.getAttribute('data-add-to-list-trigger') ?? null,
    }))()`);
    expect(afterImmediateEscape.modalOpen).toBe(true);
    expect(afterImmediateEscape.activeTrigger).toBe("candidate-101");

    // 2. Open picker -> open note editor -> focus note input -> Escape closes note editor and restores focus to edit-note button
    await session.evaluate(`document.querySelector('[data-add-to-list-trigger="candidate-101"]').click()`);
    await waitForExpr(`Boolean(document.querySelector('[data-picker-edit-note="1"]'))`);
    await session.evaluate(`document.querySelector('[data-picker-edit-note="1"]').click()`);
    await waitForExpr(`Boolean(document.querySelector('[data-picker-note-input="1"]'))`);
    await session.evaluate(`document.querySelector('[data-picker-note-input="1"]').focus()`);

    await session.pressKey("Escape");
    await waitForExpr(`!document.querySelector('[data-picker-note-form="1"]')`);

    const afterNoteEscape = await session.evaluate<{
      modalOpen: boolean;
      pickerOpen: boolean;
      activeEditNote: string | null;
    }>(`(() => ({
      modalOpen: Boolean(document.querySelector('dialog[open]')),
      pickerOpen: Boolean(document.querySelector('[data-custom-list-picker-panel="candidate-101"]')),
      activeEditNote: document.activeElement?.getAttribute('data-picker-edit-note') ?? null,
    }))()`);
    expect(afterNoteEscape.modalOpen).toBe(true);
    expect(afterNoteEscape.pickerOpen).toBe(true);
    expect(afterNoteEscape.activeEditNote).toBe("1");

    // 3. Open create-list form -> focus name input -> Escape closes create form and restores focus to new-list toggle
    await session.evaluate(`document.querySelector('[data-picker-new-list-toggle]').click()`);
    await waitForExpr(`Boolean(document.querySelector('[data-picker-new-list-name]'))`);
    await session.evaluate(`document.querySelector('[data-picker-new-list-name]').focus()`);

    await session.pressKey("Escape");
    await waitForExpr(`!document.querySelector('[data-picker-create-list-form]')`);

    const afterCreateEscape = await session.evaluate<{
      modalOpen: boolean;
      pickerOpen: boolean;
      focusedNewListToggle: boolean;
    }>(`(() => ({
      modalOpen: Boolean(document.querySelector('dialog[open]')),
      pickerOpen: Boolean(document.querySelector('[data-custom-list-picker-panel="candidate-101"]')),
      focusedNewListToggle: Boolean(document.activeElement?.hasAttribute('data-picker-new-list-toggle')),
    }))()`);
    expect(afterCreateEscape.modalOpen).toBe(true);
    expect(afterCreateEscape.pickerOpen).toBe(true);
    expect(afterCreateEscape.focusedNewListToggle).toBe(true);

    // 4. Press Escape again -> closes picker panel and restores focus to trigger, keeping modal open
    await session.pressKey("Escape");
    await waitForExpr(`!document.querySelector('[data-custom-list-picker-panel="candidate-101"]')`);

    const afterPanelEscape = await session.evaluate<{
      modalOpen: boolean;
      activeTrigger: string | null;
    }>(`(() => ({
      modalOpen: Boolean(document.querySelector('dialog[open]')),
      activeTrigger: document.activeElement?.getAttribute('data-add-to-list-trigger') ?? null,
    }))()`);
    expect(afterPanelEscape.modalOpen).toBe(true);
    expect(afterPanelEscape.activeTrigger).toBe("candidate-101");

    // 5. Press Escape while picker is closed -> dismisses parent ModalDialog
    await session.pressKey("Escape");
    await waitForExpr(`!document.querySelector('dialog[open]')`);
    expect(await session.evaluate<boolean>(`window.__pickerModalHost.isModalOpen()`)).toBe(false);

    // 6. Re-open modal -> open picker -> click close (X) button -> restores focus to trigger
    await session.evaluate(`document.querySelector('[data-open-picker-modal]').click()`);
    await waitForExpr(`Boolean(document.querySelector('dialog[open] [data-add-to-list-trigger="candidate-101"]'))`);
    await session.evaluate(`document.querySelector('[data-add-to-list-trigger="candidate-101"]').click()`);
    await waitForExpr(`Boolean(document.querySelector('[data-custom-list-picker-panel="candidate-101"]'))`);
    await session.evaluate(`(() => {
      const closeBtn = document.querySelector('[aria-label="Close list picker for The Dispossessed"]');
      closeBtn.focus();
      closeBtn.click();
    })()`);
    await waitForExpr(`!document.querySelector('[data-custom-list-picker-panel="candidate-101"]')`);

    const afterCloseButton = await session.evaluate<{
      modalOpen: boolean;
      activeTrigger: string | null;
      activeTag: string;
    }>(`(() => ({
      modalOpen: Boolean(document.querySelector('dialog[open]')),
      activeTrigger: document.activeElement?.getAttribute('data-add-to-list-trigger') ?? null,
      activeTag: document.activeElement?.tagName ?? '',
    }))()`);
    expect(afterCloseButton.modalOpen).toBe(true);
    expect(afterCloseButton.activeTrigger).toBe("candidate-101");
    expect(afterCloseButton.activeTag).toBe("BUTTON");

    // 7. Open picker -> open note editor -> start pending save -> Escape while busy does not close note form, picker, or modal
    await session.evaluate(`document.querySelector('[data-add-to-list-trigger="candidate-101"]').click()`);
    await waitForExpr(`Boolean(document.querySelector('[data-picker-edit-note="1"]'))`);
    await session.evaluate(`document.querySelector('[data-picker-edit-note="1"]').click()`);
    await waitForExpr(`Boolean(document.querySelector('[data-picker-save-note="1"]'))`);
    await session.evaluate(`(() => {
      window.__pickerFetchControl.holdNextNoteSave();
      const saveBtn = document.querySelector('[data-picker-save-note="1"]');
      saveBtn.focus();
      saveBtn.click();
    })()`);
    await waitForExpr(`document.querySelector('[data-picker-save-note="1"]')?.getAttribute('aria-busy') === 'true'`);

    await session.pressKey("Escape");
    await new Promise((r) => setTimeout(r, 40));

    const whileBusyAfterEscape = await session.evaluate<{
      modalOpen: boolean;
      pickerOpen: boolean;
      noteFormOpen: boolean;
    }>(`(() => ({
      modalOpen: Boolean(document.querySelector('dialog[open]')),
      pickerOpen: Boolean(document.querySelector('[data-custom-list-picker-panel="candidate-101"]')),
      noteFormOpen: Boolean(document.querySelector('[data-picker-note-form="1"]')),
    }))()`);
    expect(whileBusyAfterEscape.modalOpen).toBe(true);
    expect(whileBusyAfterEscape.pickerOpen).toBe(true);
    expect(whileBusyAfterEscape.noteFormOpen).toBe(true);

    await session.evaluate(`window.__pickerFetchControl.releaseNoteSave()`);
    await waitForExpr(`!document.querySelector('[data-picker-note-form="1"]')`);
  });
});
