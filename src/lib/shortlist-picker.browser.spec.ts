import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "./components/svelte-dom-test-harness";

describe("Shortlist saved_at sort and filtered next-read picker in +page.svelte", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/__virtual_shortlist_picker_entry.ts",
      files: {
        "src/lib/components/__virtual_shortlist_picker_entry.ts": `
          import { flushSync, mount } from 'svelte';
          import { applyAction } from '$app/forms';
          import { page } from '$app/state';
          import '../../routes/layout.css';
          import ReaderPage from '../../routes/+page.svelte';

          document.documentElement.setAttribute('data-theme', 'cerberus');

          const now = Date.now();
          const daysAgo = (days) => new Date(now - days * 86_400_000).toISOString();

          const books = [
            {
              id: 101,
              title: 'Fresh Discover Pick',
              author: 'Octavia E. Butler',
              synopsis: 'A newly discovered novel ready to be shortlisted.',
              cover_url: '',
              source_url: '',
              source_id: 1,
              source_name: 'Bookward Curated',
              source_enabled: true,
              quality_status: 'accepted',
              published_on: '2025-02-01',
              published_kind: 'published',
              genres: ['Sci-Fi'],
              genre_groups: ['group:Sci-Fi'],
              series_label: null,
              score: 96,
              metadata_confidence: 0.95,
              explanation: ['Strong match'],
              reason: 'Strong match',
              status: 'recommended',
              saved_at: null,
              recommendation_run_id: 'run-1',
            },
            {
              id: 201,
              title: 'The Left Hand of Darkness',
              author: 'Ursula K. Le Guin',
              synopsis: 'A lone human emissary is sent to Winter, an icy alien world where the inhabitants have no fixed gender, to persuade its nations to join a growing intergalactic collective.',
              cover_url: '',
              source_url: '',
              source_id: 1,
              source_name: 'Bookward Curated',
              source_enabled: true,
              quality_status: 'accepted',
              published_on: '1969-03-01',
              published_kind: 'published',
              genres: ['Sci-Fi'],
              genre_groups: ['group:Sci-Fi'],
              series_label: null,
              score: 94,
              metadata_confidence: 0.95,
              explanation: ['Classic speculative anthropology'],
              reason: 'Classic speculative anthropology',
              status: 'saved',
              saved_at: daysAgo(155),
              recommendation_run_id: '',
            },
            {
              id: 202,
              title: 'A Memory Called Empire',
              author: 'Arkady Martine',
              synopsis: 'Ambassador Mahit Dzmare arrives in the center of the multi-system Teixcalaanli Empire only to discover her predecessor has died.',
              cover_url: '',
              source_url: '',
              source_id: 1,
              source_name: 'Bookward Curated',
              source_enabled: true,
              quality_status: 'accepted',
              published_on: '2019-03-26',
              published_kind: 'published',
              genres: ['Sci-Fi'],
              genre_groups: ['group:Sci-Fi'],
              series_label: null,
              score: 92,
              metadata_confidence: 0.95,
              explanation: ['Political space opera'],
              reason: 'Political space opera',
              status: 'saved',
              saved_at: daysAgo(125),
              recommendation_run_id: '',
            },
            {
              id: 203,
              title: 'Piranesi',
              author: 'Susanna Clarke',
              synopsis: 'Piranesi lives in the House, perhaps he always has, exploring infinite halls and tides.',
              cover_url: '',
              source_url: '',
              source_id: 1,
              source_name: 'Bookward Curated',
              source_enabled: true,
              quality_status: 'accepted',
              published_on: '2020-09-15',
              published_kind: 'published',
              genres: ['Fantasy'],
              genre_groups: ['group:Fantasy'],
              series_label: null,
              score: 91,
              metadata_confidence: 0.95,
              explanation: ['Atmospheric literary fantasy'],
              reason: 'Atmospheric literary fantasy',
              status: 'saved',
              saved_at: daysAgo(65),
              recommendation_run_id: '',
            },
            {
              id: 204,
              title: 'Station Eleven',
              author: 'Emily St. John Mandel',
              synopsis: 'A nomadic group of actors roams the Great Lakes region twenty years after a pandemic.',
              cover_url: '',
              source_url: '',
              source_id: 1,
              source_name: 'Bookward Curated',
              source_enabled: true,
              quality_status: 'accepted',
              published_on: '2014-09-09',
              published_kind: 'published',
              genres: ['Sci-Fi'],
              genre_groups: ['group:Sci-Fi'],
              series_label: null,
              score: 95,
              metadata_confidence: 0.95,
              explanation: ['Post-apocalyptic literary fiction'],
              reason: 'Post-apocalyptic literary fiction',
              status: 'imported',
              saved_at: null,
              recommendation_run_id: '',
            },
          ];

          window.fetch = async (input) => {
            const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
            const parsed = new URL(rawUrl, 'http://bookward.test');
            if (parsed.pathname === '/api/recommendations') {
              const status = parsed.searchParams.get('status') ?? 'recommended';
              const items = books.filter((b) =>
                status === 'saved' ? (b.status === 'saved' || b.status === 'imported') : b.status === status,
              );
              return new Response(JSON.stringify({ items, has_more: false }), {
                status: 200,
                headers: { 'content-type': 'application/json' },
              });
            }
            return new Response(JSON.stringify({ ok: true }), {
              status: 200,
              headers: { 'content-type': 'application/json' },
            });
          };

          const data = {
            user: {
              id: 1,
              username: 'reader',
              display_name: 'Reader',
              role: 'admin',
              profile_id: 'legacy',
              must_change_password: false,
              auth_methods: ['password'],
            },
            recommendation_run_id: 'run-1',
            books,
            recommendations_has_more: false,
            recommendation_genres: ['group:Fantasy', 'group:Sci-Fi'],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [],
            readCount: 0,
            backupStatus: null,
            digestReview: { requested: false, ids: [], books: [] },
            sources: [],
            profile: {
              goodreads_url: '',
              goodreads_rss_last_sync_at: '',
              goodreads_rss_last_status: '',
              goodreads_rss_last_attempt_at: '',
              goodreads_rss_last_error: '',
              default_source_enabled: 1,
              librar_url: 'https://librarr.example',
              librar_connected: 1,
              librarr_url: 'https://librarr.example',
              librarr_api_key_set: true,
              librarr_media_type: 'ebook',
              embedding_backend: 'local',
              embedding_model: 'hashing-768',
              embedding_url: '',
              embedding_api_key_set: false,
              nyt_api_key_set: false,
              google_books_api_key_set: false,
              source_sync_interval_hours: 24,
              digest: {
                enabled: false,
                channels: [],
                day: 1,
                time: '08:00',
                timezone: 'UTC',
                minimum_score: 75,
                maximum_books: 5,
                only_new: true,
                app_url: 'http://bookward.test',
                discord_webhook_set: false,
                email_to: '',
                email_from: '',
                smtp_host: '',
                smtp_port: 587,
                smtp_security: 'starttls',
                smtp_username_set: false,
                smtp_password_set: false,
                last_period: '',
                last_delivery: null,
              },
              api_tokens: [],
            },
          };

          mount(ReaderPage, {
            target: document.getElementById('app')!,
            props: {
              data,
              get form() {
                return page.form;
              },
            },
          });
          Object.assign(window, {
            __flush: flushSync,
            __applyAction: applyAction,
          });
        `,
      },
    });
    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  it("sorts by Longest waiting / Recently saved, picks from filtered shortlist without immediate repeats, and clears spotlight when filtered out", async () => {
    const result = await session.evaluate<{
      oldestTitles: string[];
      newestTitles: string[];
      cardSavedAges: string[];
      pickedSciFi1: string;
      pickedSciFi2: string;
      hasMarkRead: boolean;
      hasFindLibrarr: boolean;
      spotlightAfterDismiss: boolean;
      spotlightAfterFilterOut: boolean;
      pickDisabledWhenEmpty: boolean;
      statusAnnouncements: string[];
    }>(`
      (async () => {
        const navButtons = Array.from(document.querySelectorAll('header nav button'));
        const shortlistBtn = navButtons.find((b) => b.textContent?.includes('Shortlist'));
        shortlistBtn.click();
        window.__flush();

        const selects = Array.from(document.querySelectorAll('main select'));
        // Identify selects by their LabeledSelect label text, not position:
        // the genre-exclusion select (added after Genre, before Sort by)
        // shifts positional indexes in the saved view.
        const labelTextFor = (select) =>
          document.querySelector('label[for="' + select.id + '"]')?.textContent?.trim() ?? '';
        const genreSelect = selects.find((select) => labelTextFor(select).startsWith('Genre'));
        const sortSelect = selects.find((select) => labelTextFor(select).startsWith('Sort by'));

        // 1. Sort by Longest waiting (oldest_saved): oldest first, missing saved_at last
        sortSelect.value = 'oldest_saved';
        sortSelect.dispatchEvent(new Event('change', { bubbles: true }));
        window.__flush();
        const oldestTitles = Array.from(document.querySelectorAll('article[data-book-card] h2')).map((el) => el.textContent?.trim() ?? '');
        const cardSavedAges = Array.from(document.querySelectorAll('article[data-book-card] [data-saved-age]')).map((el) => el.textContent?.trim() ?? '');

        // 2. Sort by Recently saved (newest_saved): newest first, missing saved_at last
        sortSelect.value = 'newest_saved';
        sortSelect.dispatchEvent(new Event('change', { bubbles: true }));
        window.__flush();
        const newestTitles = Array.from(document.querySelectorAll('article[data-book-card] h2')).map((el) => el.textContent?.trim() ?? '');

        // 3. Filter to Sci-Fi and click Pick one for me
        sortSelect.value = 'oldest_saved';
        sortSelect.dispatchEvent(new Event('change', { bubbles: true }));
        genreSelect.value = 'group:Sci-Fi';
        genreSelect.dispatchEvent(new Event('change', { bubbles: true }));
        window.__flush();

        const pickBtn = document.querySelector('[data-shortlist-pick-btn]');
        pickBtn.click();
        window.__flush();
        await new Promise((r) => setTimeout(r, 20));

        const spotlight = document.querySelector('[data-shortlist-spotlight]');
        const pickedSciFi1 = spotlight?.querySelector('h2')?.textContent?.trim() ?? '';
        const hasMarkRead = Boolean(spotlight?.querySelector('[data-spotlight-mark-read]'));
        const hasFindLibrarr = Boolean(spotlight?.querySelector('[data-spotlight-librarr]'));

        // 4. Reroll avoids immediate repeat
        const rerollBtn = spotlight?.querySelector('[data-spotlight-reroll]');
        rerollBtn.click();
        window.__flush();
        await new Promise((r) => setTimeout(r, 20));
        const pickedSciFi2 = document.querySelector('[data-shortlist-spotlight] h2')?.textContent?.trim() ?? '';

        const statusAnnouncements = Array.from(document.querySelectorAll('[role="status"]'))
          .map((n) => n.textContent?.trim() ?? '')
          .filter(Boolean);

        // 5. Dismiss clears spotlight
        document.querySelector('[data-spotlight-dismiss]').click();
        window.__flush();
        const spotlightAfterDismiss = Boolean(document.querySelector('[data-shortlist-spotlight]'));

        // 6. Pick again, then switch genre filter to Fantasy -> picked Sci-Fi book leaves shortlistBooks -> spotlight clears automatically
        pickBtn.click();
        window.__flush();
        genreSelect.value = 'group:Fantasy';
        genreSelect.dispatchEvent(new Event('change', { bubbles: true }));
        window.__flush();
        const spotlightAfterFilterOut = Boolean(document.querySelector('[data-shortlist-spotlight]'));

        // 7. Search with no matches -> Pick one for me button is disabled
        const searchInput = document.querySelector('input[aria-label="Search shortlist"]');
        searchInput.value = 'zzzz-no-match-book';
        searchInput.dispatchEvent(new Event('input', { bubbles: true }));
        window.__flush();
        const pickDisabledWhenEmpty = Boolean(document.querySelector('[data-shortlist-pick-btn]')?.disabled);

        return {
          oldestTitles,
          newestTitles,
          cardSavedAges,
          pickedSciFi1,
          pickedSciFi2,
          hasMarkRead,
          hasFindLibrarr,
          spotlightAfterDismiss,
          spotlightAfterFilterOut,
          pickDisabledWhenEmpty,
          statusAnnouncements,
        };
      })()
    `);

    expect(result.oldestTitles).toEqual([
      "The Left Hand of Darkness",
      "A Memory Called Empire",
      "Piranesi",
      "Station Eleven",
    ]);
    expect(result.newestTitles).toEqual([
      "Piranesi",
      "A Memory Called Empire",
      "The Left Hand of Darkness",
      "Station Eleven",
    ]);
    expect(result.cardSavedAges).toEqual([
      "Saved 5 months ago",
      "Saved 4 months ago",
      "Saved 2 months ago",
    ]);
    const sciFiTitles = [
      "The Left Hand of Darkness",
      "A Memory Called Empire",
      "Station Eleven",
    ];
    expect(sciFiTitles).toContain(result.pickedSciFi1);
    expect(sciFiTitles).toContain(result.pickedSciFi2);
    expect(result.pickedSciFi2).not.toBe(result.pickedSciFi1);
    expect(result.hasMarkRead).toBe(true);
    expect(result.hasFindLibrarr).toBe(true);
    expect(result.spotlightAfterDismiss).toBe(false);
    expect(result.spotlightAfterFilterOut).toBe(false);
    expect(result.pickDisabledWhenEmpty).toBe(true);
    expect(result.statusAnnouncements.some((msg) => msg.startsWith("Picked "))).toBe(true);
  });

  it("reorders shortlisted books in Custom order via Move down, Move to top, and direct position input with focus and announcements", async () => {
    const result = await session.evaluate<{
      initialTitles: string[];
      initialInputValues: string[];
      topDisabledOnFirst: boolean;
      upDisabledOnFirst: boolean;
      downDisabledOnLast: boolean;
      afterMoveDownTitles: string[];
      afterMoveTopTitles: string[];
      afterDirectInputTitles: string[];
      filteredGlobalValues: string[];
      filteredUpDisabled: boolean;
      filteredDownDisabled: boolean;
      filteredTopEnabled: boolean;
      announcementAfterInput: string;
      focusedAttrAfterTop: string | null;
    }>(`
      (async () => {
        const selects = Array.from(document.querySelectorAll('main select'));
        const labelTextFor = (select) =>
          document.querySelector('label[for="' + select.id + '"]')?.textContent?.trim() ?? '';
        const genreSelect = selects.find((select) => labelTextFor(select).startsWith('Genre'));
        const sortSelect = selects.find((select) => labelTextFor(select).startsWith('Sort by'));
        const searchInput = document.querySelector('input[aria-label="Search shortlist"]');

        // Clear filters from previous test
        if (searchInput) {
          searchInput.value = '';
          searchInput.dispatchEvent(new Event('input', { bubbles: true }));
        }
        genreSelect.value = '';
        genreSelect.dispatchEvent(new Event('change', { bubbles: true }));
        sortSelect.value = 'custom';
        sortSelect.dispatchEvent(new Event('change', { bubbles: true }));
        window.__flush();

        // In-memory stub for PUT /api/recommendations/:id/shortlist-position
        let order = Array.from(document.querySelectorAll('article[data-book-card]')).map((el) =>
          Number(el.getAttribute('data-book-card')),
        );
        const origFetch = window.fetch;
        window.fetch = async (input, init) => {
          const url = typeof input === 'string' ? input : input.url;
          const match = /\\/api\\/recommendations\\/(\\d+)\\/shortlist-position/.exec(url);
          if (match && init?.method === 'PUT') {
            const id = Number(match[1]);
            const body = JSON.parse(String(init.body || '{}'));
            const target = Math.max(1, Math.min(Number(body.shortlist_position), order.length));
            order = order.filter((item) => item !== id);
            order.splice(target - 1, 0, id);
            return new Response(
              JSON.stringify({
                id,
                shortlist_position: target,
                status: 'saved',
                positions: order.map((itemId, idx) => ({ id: itemId, shortlist_position: idx + 1 })),
                job_id: null,
              }),
              { status: 200, headers: { 'content-type': 'application/json' } },
            );
          }
          return origFetch(input, init);
        };

        try {
          const readTitles = () =>
            Array.from(document.querySelectorAll('article[data-book-card] h2')).map((el) =>
              el.textContent?.trim() ?? '',
            );
          const readInputs = () =>
            Array.from(document.querySelectorAll('[data-shortlist-position-input]')).map((el) =>
              el.value,
            );

          const initialTitles = readTitles();
          const initialInputValues = readInputs();
          const firstId = order[0];
          const lastId = order[order.length - 1];
          const topDisabledOnFirst = Boolean(document.querySelector('[data-shortlist-move-top="' + firstId + '"]')?.disabled);
          const upDisabledOnFirst = Boolean(document.querySelector('[data-shortlist-move-up="' + firstId + '"]')?.disabled);
          const downDisabledOnLast = Boolean(document.querySelector('[data-shortlist-move-down="' + lastId + '"]')?.disabled);

          // 1. Move first card down to #2
          document.querySelector('[data-shortlist-move-down="' + firstId + '"]').click();
          await new Promise((r) => setTimeout(r, 40));
          window.__flush();
          const afterMoveDownTitles = readTitles();

          // 2. Move last card to top (#1) and verify focus moves to its position input
          document.querySelector('[data-shortlist-move-top="' + lastId + '"]').click();
          await new Promise((r) => setTimeout(r, 40));
          window.__flush();
          const afterMoveTopTitles = readTitles();
          const focusedAttrAfterTop = document.activeElement?.getAttribute('data-shortlist-position-input') ?? null;

          // 3. Type position 2 in the 4th card's input and press Enter
          const fourthId = order[3];
          const fourthInput = document.querySelector('[data-shortlist-position-input="' + fourthId + '"]');
          fourthInput.focus();
          fourthInput.value = '2';
          fourthInput.dispatchEvent(new Event('input', { bubbles: true }));
          fourthInput.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
          await new Promise((r) => setTimeout(r, 40));
          window.__flush();
          const afterDirectInputTitles = readTitles();

          const statusTexts = Array.from(document.querySelectorAll('[role="status"]'))
            .map((n) => n.textContent?.trim() ?? '')
            .filter(Boolean);
          const announcementAfterInput = statusTexts.find((msg) => msg.includes('position #2 of 4')) ?? '';

          // 4. Apply genre filter hiding part of the shortlist:
          // global #N stays visible, Move up/down disabled, Move to top still enabled on non-#1
          genreSelect.value = 'group:Sci-Fi';
          genreSelect.dispatchEvent(new Event('change', { bubbles: true }));
          window.__flush();
          const filteredGlobalValues = readInputs();
          const nonFirstVisibleCard = Array.from(document.querySelectorAll('article[data-book-card]'))
            .map((el) => Number(el.getAttribute('data-book-card')))
            .find((id) => order.indexOf(id) > 0);
          const filteredUpDisabled = Boolean(document.querySelector('[data-shortlist-move-up="' + nonFirstVisibleCard + '"]')?.disabled);
          const filteredDownDisabled = Boolean(document.querySelector('[data-shortlist-move-down="' + nonFirstVisibleCard + '"]')?.disabled);
          const filteredTopEnabled = !Boolean(document.querySelector('[data-shortlist-move-top="' + nonFirstVisibleCard + '"]')?.disabled);

          return {
            initialTitles,
            initialInputValues,
            topDisabledOnFirst,
            upDisabledOnFirst,
            downDisabledOnLast,
            afterMoveDownTitles,
            afterMoveTopTitles,
            afterDirectInputTitles,
            filteredGlobalValues,
            filteredUpDisabled,
            filteredDownDisabled,
            filteredTopEnabled,
            announcementAfterInput,
            focusedAttrAfterTop,
          };
        } finally {
          window.fetch = origFetch;
        }
      })()
    `);

    // Initial custom order falls back to score desc from the test fixture
    expect(result.initialTitles).toEqual([
      "Station Eleven",
      "The Left Hand of Darkness",
      "A Memory Called Empire",
      "Piranesi",
    ]);
    expect(result.initialInputValues).toEqual(["#1", "#2", "#3", "#4"]);
    expect(result.topDisabledOnFirst).toBe(true);
    expect(result.upDisabledOnFirst).toBe(true);
    expect(result.downDisabledOnLast).toBe(true);

    // After Move down on Station Eleven (#1 -> #2)
    expect(result.afterMoveDownTitles).toEqual([
      "The Left Hand of Darkness",
      "Station Eleven",
      "A Memory Called Empire",
      "Piranesi",
    ]);
    // After Move to top on Piranesi (#4 -> #1)
    expect(result.afterMoveTopTitles).toEqual([
      "Piranesi",
      "The Left Hand of Darkness",
      "Station Eleven",
      "A Memory Called Empire",
    ]);
    expect(result.focusedAttrAfterTop).not.toBeNull();
    // After typing 2 + Enter on A Memory Called Empire (#4 -> #2)
    expect(result.afterDirectInputTitles).toEqual([
      "Piranesi",
      "A Memory Called Empire",
      "The Left Hand of Darkness",
      "Station Eleven",
    ]);
    expect(result.announcementAfterInput).toContain(
      "Moved A Memory Called Empire to position #2 of 4.",
    );
    // Sci-Fi books are A Memory Called Empire (#2), The Left Hand of Darkness (#3), Station Eleven (#4)
    expect(result.filteredGlobalValues).toEqual(["#2", "#3", "#4"]);
    expect(result.filteredUpDisabled).toBe(true);
    expect(result.filteredDownDisabled).toBe(true);
    expect(result.filteredTopEnabled).toBe(true);
  });

  it("restores shortlist rank on undo and clears stale overrides so re-shortlisted books can be immediately reordered", async () => {
    const result = await session.evaluate<{
      afterRemoveTitles: string[];
      afterRemoveInputs: string[];
      afterUndoTitles: string[];
      afterUndoInputs: string[];
      afterResaveTitles: string[];
      putCallsOnResavedTop: number;
      afterImmediateReorderTitles: string[];
    }>(`
      (async () => {
        const waitFor = async (predicate, label) => {
          for (let i = 0; i < 120; i++) {
            if (predicate()) return;
            await new Promise((r) => setTimeout(r, 20));
          }
          throw new Error('Timed out waiting for ' + label);
        };
        const readTitles = () =>
          Array.from(document.querySelectorAll('article[data-book-card] h2')).map((el) =>
            el.textContent?.trim() ?? '',
          );
        const readInputs = () =>
          Array.from(document.querySelectorAll('[data-shortlist-position-input]')).map((el) =>
            el.value,
          );

        // Clear genre filter from previous test so all 4 ranked books are visible in Custom order
        const selects = Array.from(document.querySelectorAll('main select'));
        const labelTextFor = (select) =>
          document.querySelector('label[for="' + select.id + '"]')?.textContent?.trim() ?? '';
        const genreSelect = selects.find((select) => labelTextFor(select).startsWith('Genre'));
        genreSelect.value = '';
        genreSelect.dispatchEvent(new Event('change', { bubbles: true }));
        window.__flush();

        // Current order after previous test: 203 (#1), 202 (#2), 201 (#3), 204 (#4)
        let rankedOrder = [203, 202, 201, 204];
        let putCalls = 0;
        const origFetch = window.fetch;
        const origMockFormAction = window.__mockFormAction;

        window.fetch = async (input, init) => {
          const url = typeof input === 'string' ? input : input.url;
          const match = /\\/api\\/recommendations\\/(\\d+)\\/shortlist-position/.exec(url);
          if (match && init?.method === 'PUT') {
            putCalls += 1;
            const id = Number(match[1]);
            const body = JSON.parse(String(init.body || '{}'));
            const target = Math.max(1, Math.min(Number(body.shortlist_position), rankedOrder.length + (rankedOrder.includes(id) ? 0 : 1)));
            rankedOrder = rankedOrder.filter((item) => item !== id);
            rankedOrder.splice(target - 1, 0, id);
            return new Response(
              JSON.stringify({
                id,
                shortlist_position: target,
                status: 'saved',
                positions: rankedOrder.map((itemId, idx) => ({ id: itemId, shortlist_position: idx + 1 })),
                job_id: null,
              }),
              { status: 200, headers: { 'content-type': 'application/json' } },
            );
          }
          return origFetch(input, init);
        };

        window.__mockFormAction = async ({ action, formData }) => {
          const id = Number(formData.get('id'));
          if (action.search.includes('/decide')) {
            const status = String(formData.get('status') ?? '');
            if (status === 'recommended') {
              rankedOrder = rankedOrder.filter((item) => item !== id);
              const result = {
                type: 'success',
                status: 200,
                data: {
                  message: 'Removed from your shortlist.',
                  undo_id: 901,
                  id,
                  undo_label: 'removing this book from your shortlist',
                  delta: {
                    books: [{ id, status: 'recommended', shortlist_position: null }],
                    shortlistPositions: rankedOrder.map((itemId, idx) => ({
                      id: itemId,
                      shortlist_position: idx + 1,
                    })),
                  },
                },
              };
              return {
                result,
                apply: async () => {
                  await window.__applyAction(result);
                },
              };
            }
            if (status === 'saved') {
              const result = {
                type: 'success',
                status: 200,
                data: {
                  message: 'Saved to your shortlist.',
                  undo_id: 902,
                  id,
                  undo_label: 'shortlisting this book',
                  delta: {
                    books: [{ id, status: 'saved', shortlist_position: null }],
                  },
                },
              };
              return {
                result,
                apply: async () => {
                  await window.__applyAction(result);
                },
              };
            }
          }
          if (action.search.includes('/undoDecision')) {
            rankedOrder = [id, ...rankedOrder.filter((item) => item !== id)];
            const result = {
              type: 'success',
              status: 200,
              data: {
                message: 'Decision undone.',
                delta: {
                  books: [{ id, status: 'saved', shortlist_position: 1 }],
                  shortlistPositions: rankedOrder.map((itemId, idx) => ({
                    id: itemId,
                    shortlist_position: idx + 1,
                  })),
                },
                undone_items: [{ id, status: 'saved' }],
              },
            };
            return {
              result,
              apply: async () => {
                await window.__applyAction(result);
              },
            };
          }
          return undefined;
        };

        try {
          // 1. Remove Piranesi (203, #1) from shortlist
          const removeBtn1 = document.querySelector('[data-book-card="203"] [data-card-action="restore"]');
          if (!removeBtn1) throw new Error('Remove button missing on card 203');
          removeBtn1.click();
          const undoBtn = () =>
            Array.from(document.querySelectorAll('button')).find(
              (b) => b.textContent?.trim() === 'Undo',
            ) ?? null;
          await waitFor(
            () => !document.querySelector('[data-book-card="203"]') && Boolean(undoBtn()),
            'card 203 removed from shortlist and undo toast visible',
          );
          window.__flush();
          const afterRemoveTitles = readTitles();
          const afterRemoveInputs = readInputs();

          // 2. Click Undo in toast -> Piranesi returns at #1 and remaining shift back to #2, #3, #4
          undoBtn().click();
          await waitFor(
            () => Boolean(document.querySelector('[data-book-card="203"]')),
            'card 203 restored by undo',
          );
          window.__flush();
          const afterUndoTitles = readTitles();
          const afterUndoInputs = readInputs();

          // 3. Remove Piranesi (203) again, switch to Discover, re-shortlist it, and return to Shortlist
          document.querySelector('[data-book-card="203"] [data-card-action="restore"]').click();
          await waitFor(
            () => !document.querySelector('[data-book-card="203"]'),
            'card 203 removed second time',
          );
          const discoverNav = Array.from(document.querySelectorAll('nav button, nav a')).find(
            (el) => el.textContent?.trim().startsWith('Discover'),
          );
          discoverNav.click();
          await waitFor(
            () => Boolean(document.querySelector('[data-book-card="203"] [data-card-action="save"]')),
            'card 203 visible in Discover',
          );
          document.querySelector('[data-book-card="203"] [data-card-action="save"]').click();
          await new Promise((r) => setTimeout(r, 40));
          const shortlistNav = Array.from(document.querySelectorAll('nav button, nav a')).find(
            (el) => el.textContent?.trim().startsWith('Shortlist'),
          );
          shortlistNav.click();
          await waitFor(
            () => Boolean(document.querySelector('[data-book-card="203"]')),
            'card 203 back in Shortlist after re-save',
          );
          window.__flush();
          const afterResaveTitles = readTitles();

          // 4. Immediately reorder Piranesi back to #1 -> must hit PUT API (not early-return on stale override)
          const putBefore = putCalls;
          document.querySelector('[data-shortlist-move-top="203"]').click();
          await new Promise((r) => setTimeout(r, 40));
          window.__flush();
          const putCallsOnResavedTop = putCalls - putBefore;
          const afterImmediateReorderTitles = readTitles();

          return {
            afterRemoveTitles,
            afterRemoveInputs,
            afterUndoTitles,
            afterUndoInputs,
            afterResaveTitles,
            putCallsOnResavedTop,
            afterImmediateReorderTitles,
          };
        } finally {
          window.fetch = origFetch;
          window.__mockFormAction = origMockFormAction;
        }
      })()
    `);

    expect(result.afterRemoveTitles).toEqual([
      "A Memory Called Empire",
      "The Left Hand of Darkness",
      "Station Eleven",
    ]);
    expect(result.afterRemoveInputs).toEqual(["#1", "#2", "#3"]);
    expect(result.afterUndoTitles).toEqual([
      "Piranesi",
      "A Memory Called Empire",
      "The Left Hand of Darkness",
      "Station Eleven",
    ]);
    expect(result.afterUndoInputs).toEqual(["#1", "#2", "#3", "#4"]);
    // Re-shortlisted Piranesi is unranked (falls after ranked #1..#3)
    expect(result.afterResaveTitles).toEqual([
      "A Memory Called Empire",
      "The Left Hand of Darkness",
      "Station Eleven",
      "Piranesi",
    ]);
    expect(result.putCallsOnResavedTop).toBe(1);
    expect(result.afterImmediateReorderTitles).toEqual([
      "Piranesi",
      "A Memory Called Empire",
      "The Left Hand of Darkness",
      "Station Eleven",
    ]);
  });
});
