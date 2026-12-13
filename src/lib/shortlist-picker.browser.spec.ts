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
            recommendation_genres: ['Fantasy', 'Sci-Fi'],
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
            props: { data, form: null },
          });
          (window as unknown as { __flush: typeof flushSync }).__flush = flushSync;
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
        genreSelect.value = 'Sci-Fi';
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
        genreSelect.value = 'Fantasy';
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
});
