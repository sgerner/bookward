import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession, OPEN_BOOK_DETAILS,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ReadingHistoryPanel per-book quotes drawer and cross-library search in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/reader/__virtual_quotes_entry.ts",
      files: {
        "src/lib/components/reader/__virtual_QuotesHost.svelte": `
          <script lang="ts">
            import ReadingHistoryPanel from './ReadingHistoryPanel.svelte';

            const cacheKey = {};
            const sessionKey = {};
            const announcements: Array<{ kind: string; message: string }> = [];

            (window as unknown as Record<string, unknown>).__quotesCallbacks = {
              getAnnouncements: () => announcements.map((entry) => ({ ...entry })),
            };
          </script>

          <main>
            <ReadingHistoryPanel
              {cacheKey}
              {sessionKey}
              isOpen={true}
              serverHistory={[]}
              decisionsSearch=""
              browserTimeZone="UTC"
              profileHeaders={{}}
              announceActionSuccess={(message) => {
                announcements.push({ kind: 'success', message });
              }}
              announceActionError={(message) => {
                announcements.push({ kind: 'error', message });
              }}
            />
          </main>
        `,
        "src/lib/components/reader/__virtual_quotes_entry.ts": `
          import { mount } from 'svelte';
          import Host from './__virtual_QuotesHost.svelte';

          interface QuoteRow {
            id: number;
            read_id: number;
            quote_text: string;
            location_type: 'page' | 'chapter' | 'percent' | null;
            location_value: string | null;
            note: string;
            tags: string[];
            created_at: string;
            updated_at: string;
            review_state?: 'active' | 'mastered' | 'archived';
            review_interval_days?: number;
            review_count?: number;
            next_review_at?: string | null;
            last_reviewed_at?: string | null;
          }

          let nextQuoteId = 300;
          const startedSeries = [
            {
              series_name: 'The Locked Tomb',
              series_key: 'the locked tomb',
              author: 'Tamsyn Muir',
              author_key: 'tamsyn muir',
              books_read: 1,
              highest_volume_read: '1',
              average_rating: 5,
              last_read_at: '2026-02-01',
              read_ids: [1],
              next_in_shortlist: 1,
              next_in_discover: 0,
              muted: false,
              note: '',
              note_updated_at: null as string | null,
            },
          ];
          const items = [
            {
              id: 1,
              title: 'Piranesi',
              author: 'Susanna Clarke',
              additional_authors: '',
              series_name: 'The Locked Tomb',
              series_key: 'the locked tomb',
              series_volume: '1',
              rating: 5,
              read_at: '2026-02-14',
              source: 'manual',
              created_at: '2026-02-14 12:00:00',
              review: 'Luminous and strange.',
              exclude_from_recommendations: false,
              page_count: 272,
              genres: ['Fantasy'],
              rank_score: null,
              algorithm_score: 88.4,
              algorithm_explanation: [],
              metadata_confidence: 1,
              completions: [
                {
                  id: 101,
                  read_id: 1,
                  read_at: '2026-02-14',
                  rating: 5,
                  review: 'Luminous and strange.',
                  source: 'manual',
                  created_at: '2026-02-14 12:00:00',
                },
              ],
              quotes: [
                {
                  id: 201,
                  read_id: 1,
                  quote_text: 'The Beauty of the House is immeasurable; its Kindness infinite.',
                  location_type: 'page',
                  location_value: '19',
                  note: 'Opening invocation',
                  tags: ['wonder', 'craft'],
                  created_at: '2026-02-14 12:05:00',
                  updated_at: '2026-02-14 12:05:00',
                },
              ] as QuoteRow[],
              quote_count: 1,
            },
            {
              id: 2,
              title: 'The Left Hand of Darkness',
              author: 'Ursula K. Le Guin',
              additional_authors: '',
              rating: 5,
              read_at: '2025-11-12',
              source: 'manual',
              created_at: '2025-11-12 12:00:00',
              review: '',
              exclude_from_recommendations: false,
              page_count: 304,
              genres: ['Science Fiction'],
              rank_score: null,
              algorithm_score: 91.2,
              algorithm_explanation: [],
              metadata_confidence: 1,
              completions: [
                {
                  id: 102,
                  read_id: 2,
                  read_at: '2025-11-12',
                  rating: 5,
                  review: '',
                  source: 'manual',
                  created_at: '2025-11-12 12:00:00',
                },
              ],
              quotes: [] as QuoteRow[],
              quote_count: 0,
            },
          ];

          const requests: Array<{ method: string; url: string; body: unknown }> = [];
          (window as unknown as Record<string, unknown>).__quotesRequests = requests;

          const jsonResponse = (body: unknown, status = 200) =>
            new Response(JSON.stringify(body), {
              status,
              headers: { 'content-type': 'application/json' },
            });

          window.fetch = async (input, init) => {
            const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
            const method = (init?.method ?? 'GET').toUpperCase();
            const parsedBody =
              typeof init?.body === 'string' && init.body.length > 0
                ? JSON.parse(init.body)
                : null;
            requests.push({ method, url, body: parsedBody });

            if (url.startsWith('/api/export/quotes') && method === 'GET') {
              const parsed = new URL(url, 'http://bookward.test');
              const fmt = parsed.searchParams.get('format') ?? 'markdown';
              const isCsv = fmt === 'csv';
              return new Response(
                isCsv
                  ? 'Book Title,Book Author,Quote,Note,Location,Tags,Review State,Created At\\r\\n'
                  : '# Bookward Quotes\\n\\n> Sample quote\\n',
                {
                  status: 200,
                  headers: {
                    'content-type': isCsv
                      ? 'text/csv; charset=utf-8'
                      : 'text/markdown; charset=utf-8',
                    'content-disposition': isCsv
                      ? 'attachment; filename="bookward-quotes-2026-07-15.csv"'
                      : 'attachment; filename="bookward-quotes-2026-07-15.md"',
                  },
                },
              );
            }

            if (url.startsWith('/api/reading-history/scores')) {
              return jsonResponse({ scores: {} });
            }
            if (url === '/api/reading-history/started-series' && method === 'GET') {
              return jsonResponse({
                items: structuredClone(startedSeries),
                total: startedSeries.length,
              });
            }
            if (url === '/api/entity-notes' && method === 'PUT') {
              const key = String(parsedBody?.entity_key ?? '').trim().toLowerCase();
              const note = String(parsedBody?.note ?? '').trim();
              const updatedAt = note ? '2026-04-15 12:00:00' : null;
              const target = startedSeries.find((s) => s.series_key === key);
              if (target) {
                target.note = note;
                target.note_updated_at = updatedAt;
              }
              return jsonResponse({
                entity_type: parsedBody?.entity_type ?? 'series',
                entity_key: key,
                note,
                updated_at: updatedAt,
              });
            }
            if (url === '/api/reading-history' && method === 'GET') {
              return jsonResponse({ items: structuredClone(items) });
            }

            const postMatch = url.match(/^\\/api\\/reading-history\\/(\\d+)\\/quotes$/);
            if (postMatch && method === 'POST') {
              const readId = Number(postMatch[1]);
              const item = items.find((row) => row.id === readId);
              if (!item) return jsonResponse({ message: 'Read entry not found' }, 404);
              const created: QuoteRow = {
                id: ++nextQuoteId,
                read_id: readId,
                quote_text: String(parsedBody?.quote_text ?? ''),
                location_type: parsedBody?.location_type ?? null,
                location_value: parsedBody?.location_value ?? null,
                note: String(parsedBody?.note ?? ''),
                tags: Array.isArray(parsedBody?.tags) ? parsedBody.tags.map(String) : [],
                created_at: '2026-04-10 10:00:00',
                updated_at: '2026-04-10 10:00:00',
              };
              item.quotes = [created, ...item.quotes];
              item.quote_count = item.quotes.length;
              return jsonResponse({
                quote: structuredClone(created),
                quotes: structuredClone(item.quotes),
                quote_count: item.quote_count,
              }, 201);
            }

            const itemMatch = url.match(/^\\/api\\/reading-history\\/(\\d+)\\/quotes\\/(\\d+)$/);
            if (itemMatch && method === 'PUT') {
              const readId = Number(itemMatch[1]);
              const quoteId = Number(itemMatch[2]);
              const item = items.find((row) => row.id === readId);
              const quote = item?.quotes.find((q) => q.id === quoteId);
              if (!item || !quote) return jsonResponse({ message: 'Quote entry not found' }, 404);
              if (parsedBody && 'quote_text' in parsedBody) quote.quote_text = String(parsedBody.quote_text);
              if (parsedBody && 'location_type' in parsedBody) quote.location_type = parsedBody.location_type;
              if (parsedBody && 'location_value' in parsedBody) quote.location_value = parsedBody.location_value;
              if (parsedBody && 'note' in parsedBody) quote.note = String(parsedBody.note ?? '');
              if (parsedBody && 'tags' in parsedBody && Array.isArray(parsedBody.tags)) {
                quote.tags = parsedBody.tags.map(String);
              }
              if (parsedBody && 'review_state' in parsedBody && typeof parsedBody.review_state === 'string') {
                quote.review_state = parsedBody.review_state as 'active' | 'mastered' | 'archived';
                if (quote.review_state === 'active') {
                  quote.review_interval_days = 0;
                  quote.next_review_at = null;
                } else {
                  quote.next_review_at = null;
                }
              }
              quote.updated_at = '2026-04-11 10:00:00';
              return jsonResponse({
                quote: structuredClone(quote),
                quotes: structuredClone(item.quotes),
                quote_count: item.quote_count,
              });
            }

            if (itemMatch && method === 'DELETE') {
              const readId = Number(itemMatch[1]);
              const quoteId = Number(itemMatch[2]);
              const item = items.find((row) => row.id === readId);
              if (!item) return jsonResponse({ message: 'Read entry not found' }, 404);
              item.quotes = item.quotes.filter((q) => q.id !== quoteId);
              item.quote_count = item.quotes.length;
              return jsonResponse({
                deleted_id: quoteId,
                quotes: structuredClone(item.quotes),
                quote_count: item.quote_count,
              });
            }

            if (url === '/api/quotes/import/preview' && method === 'POST') {
              const formFiles =
                init?.body instanceof FormData
                  ? [...init.body.getAll('file'), ...init.body.getAll('files')].filter(
                      (entry): entry is File =>
                        typeof entry === 'object' && entry !== null && 'name' in entry,
                    )
                  : [];
              const uploadedNames = formFiles.map((f) => String(f.name));
              const uploadedName = uploadedNames[0] ?? '';
              if (
                uploadedNames.length === 2 &&
                uploadedNames.every((n) => n.endsWith('.sqlite') || n.endsWith('.db'))
              ) {
                return jsonResponse({
                  source: 'apple_books_sqlite',
                  total_entries: 1,
                  matched_books: 1,
                  ready_to_import: 1,
                  duplicates: 0,
                  notes_merged: 0,
                  skipped_bookmarks: 0,
                  skipped_invalid: 0,
                  unmatched_quotes: 0,
                  unmatched_books: [],
                  truncated_unmatched_books: 0,
                  items: [
                    {
                      read_id: 1,
                      book_title: 'Piranesi',
                      book_author: 'Susanna Clarke',
                      quote_text: 'The House is alive with tides.',
                      location_type: 'chapter',
                      location_value: 'The First Northern Hall',
                      note: 'Apple Books note',
                      tags: ['wonder'],
                      action: 'import',
                    },
                  ],
                  truncated_items: 0,
                });
              }
              if (uploadedName.endsWith('.md')) {
                return jsonResponse({
                  source: 'koreader_markdown',
                  total_entries: 1,
                  matched_books: 1,
                  ready_to_import: 1,
                  duplicates: 0,
                  notes_merged: 0,
                  skipped_bookmarks: 0,
                  skipped_invalid: 0,
                  unmatched_quotes: 0,
                  unmatched_books: [],
                  truncated_unmatched_books: 0,
                  items: [
                    {
                      read_id: 1,
                      book_title: 'Piranesi',
                      book_author: 'Susanna Clarke',
                      quote_text: 'The tides obey a calendar of their own.',
                      location_type: 'page',
                      location_value: '19',
                      note: 'KOReader markdown note',
                      tags: ['memory'],
                      action: 'import',
                    },
                  ],
                  truncated_items: 0,
                });
              }
              if (uploadedName.endsWith('.json')) {
                return jsonResponse({
                  source: 'koreader_json',
                  total_entries: 1,
                  matched_books: 1,
                  ready_to_import: 1,
                  duplicates: 0,
                  notes_merged: 0,
                  skipped_bookmarks: 0,
                  skipped_invalid: 0,
                  unmatched_quotes: 0,
                  unmatched_books: [],
                  truncated_unmatched_books: 0,
                  items: [
                    {
                      read_id: 2,
                      book_title: 'The Left Hand of Darkness',
                      book_author: 'Ursula K. Le Guin',
                      quote_text: 'Light is the left hand of darkness.',
                      location_type: 'page',
                      location_value: '233',
                      note: 'KOReader JSON note',
                      tags: ['poetry'],
                      action: 'import',
                    },
                  ],
                  truncated_items: 0,
                });
              }
              if (uploadedName.endsWith('.sqlite') || uploadedName.endsWith('.db')) {
                return jsonResponse({
                  source: 'kobo_sqlite',
                  total_entries: 2,
                  matched_books: 1,
                  ready_to_import: 1,
                  duplicates: 0,
                  notes_merged: 0,
                  skipped_bookmarks: 1,
                  skipped_invalid: 0,
                  unmatched_quotes: 0,
                  unmatched_books: [],
                  truncated_unmatched_books: 0,
                  items: [
                    {
                      read_id: 2,
                      book_title: 'The Left Hand of Darkness',
                      book_author: 'Ursula K. Le Guin',
                      quote_text: 'Truth is a matter of the imagination.',
                      location_type: 'chapter',
                      location_value: 'Chapter 1',
                      note: 'Opening reflection',
                      tags: ['imagination', 'craft'],
                      action: 'import',
                    },
                  ],
                  truncated_items: 0,
                });
              }
              return jsonResponse({
                source: 'kindle_clippings',
                total_entries: 4,
                matched_books: 1,
                ready_to_import: 1,
                duplicates: 1,
                notes_merged: 0,
                skipped_bookmarks: 1,
                skipped_invalid: 0,
                unmatched_quotes: 1,
                unmatched_books: [
                  { title: 'Unmatched Novel', author: 'Unknown Author', quote_count: 1 },
                ],
                truncated_unmatched_books: 0,
                items: [
                  {
                    read_id: 2,
                    book_title: 'The Left Hand of Darkness',
                    book_author: 'Ursula K. Le Guin',
                    quote_text: 'It is good to have an end to journey toward; but it is the journey that matters, in the end.',
                    location_type: null,
                    location_value: null,
                    note: 'Kindle loc. 512-516',
                    tags: ['journey'],
                    action: 'import',
                  },
                ],
                truncated_items: 0,
              });
            }

            if (url === '/api/quotes/import' && method === 'POST') {
              const target = items.find((row) => row.id === 2);
              if (target) {
                const importedQuote: QuoteRow = {
                  id: ++nextQuoteId,
                  read_id: 2,
                  quote_text: 'It is good to have an end to journey toward; but it is the journey that matters, in the end.',
                  location_type: null,
                  location_value: null,
                  note: 'Kindle loc. 512-516',
                  tags: [],
                  created_at: '2026-04-12 10:00:00',
                  updated_at: '2026-04-12 10:00:00',
                };
                target.quotes = [importedQuote, ...target.quotes];
                target.quote_count = target.quotes.length;
              }
              return jsonResponse({
                source: 'kindle_clippings',
                total_entries: 4,
                matched_books: 1,
                imported: 1,
                notes_merged: 0,
                duplicates: 1,
                skipped_bookmarks: 1,
                skipped_invalid: 0,
                unmatched_quotes: 1,
                unmatched_books: [
                  { title: 'Unmatched Novel', author: 'Unknown Author', quote_count: 1 },
                ],
                truncated_unmatched_books: 0,
                updated_read_ids: [2],
              });
            }

            if (url === '/api/quotes/tags' && method === 'GET') {
              const counts = new Map<string, number>();
              for (const book of items) {
                for (const q of book.quotes) {
                  for (const tag of q.tags ?? []) {
                    counts.set(tag, (counts.get(tag) ?? 0) + 1);
                  }
                }
              }
              const tags = Array.from(counts.entries())
                .map(([tag, count]) => ({ tag, count }))
                .sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag));
              return jsonResponse({ tags, total: tags.length });
            }

            if (
              url.startsWith('/api/quotes/resurface') &&
              (method === 'GET' || method === 'POST')
            ) {
              const parsedUrl = new URL(url, 'http://bookward.test');
              const excludeIdRaw =
                method === 'POST'
                  ? parsedBody?.exclude_id
                  : parsedUrl.searchParams.get('exclude_id');
              const excludeId = excludeIdRaw ? Number(excludeIdRaw) : null;
              const tagRaw =
                method === 'POST'
                  ? parsedBody?.tag ?? parsedUrl.searchParams.get('tag')
                  : parsedUrl.searchParams.get('tag');
              const tagFilter = typeof tagRaw === 'string' ? tagRaw.trim().toLowerCase() : '';
              const actionRaw =
                method === 'POST' && typeof parsedBody?.action === 'string'
                  ? parsedBody.action.trim().toLowerCase()
                  : '';
              const actionQuoteId =
                method === 'POST' && typeof parsedBody?.quote_id === 'number'
                  ? parsedBody.quote_id
                  : null;

              let reviewedQuote: (QuoteRow & { book_title: string; book_author: string }) | null = null;
              if (actionRaw && actionQuoteId) {
                for (const book of items) {
                  const found = book.quotes.find((q) => q.id === actionQuoteId);
                  if (found) {
                    const currentInterval = found.review_interval_days ?? 0;
                    const currentCount = found.review_count ?? 0;
                    if (actionRaw === 'soon') {
                      found.review_state = 'active';
                      found.review_interval_days = 1;
                      found.review_count = currentCount + 1;
                      found.next_review_at = '2026-05-02 10:00:00.000000';
                    } else if (actionRaw === 'later') {
                      found.review_state = 'active';
                      found.review_interval_days = currentInterval < 3 ? 3 : currentInterval * 2;
                      found.review_count = currentCount + 1;
                      found.next_review_at = '2026-05-04 10:00:00.000000';
                    } else if (actionRaw === 'someday') {
                      found.review_state = 'active';
                      found.review_interval_days = Math.max(14, currentInterval * 3);
                      found.review_count = currentCount + 1;
                      found.next_review_at = '2026-05-15 10:00:00.000000';
                    } else if (actionRaw === 'master') {
                      found.review_state = 'mastered';
                      found.review_count = currentCount + 1;
                      found.next_review_at = null;
                    } else if (actionRaw === 'archive') {
                      found.review_state = 'archived';
                      found.next_review_at = null;
                    }
                    found.last_reviewed_at = '2026-05-01 10:00:00.000000';
                    reviewedQuote = {
                      ...found,
                      book_title: book.title,
                      book_author: book.author,
                    };
                    break;
                  }
                }
              }

              const scoped = items
                .flatMap((book) =>
                  book.quotes.map((q) => ({
                    ...q,
                    review_state: q.review_state ?? 'active',
                    book_title: book.title,
                    book_author: book.author,
                  })),
                )
                .filter((q) => !tagFilter || (q.tags ?? []).includes(tagFilter));

              const active = scoped.filter((q) => q.review_state === 'active');
              const masteredCount = scoped.filter((q) => q.review_state === 'mastered').length;
              const archivedCount = scoped.filter((q) => q.review_state === 'archived').length;
              const due = active.filter((q) => !q.next_review_at);
              const upcoming = active.filter((q) => Boolean(q.next_review_at));
              due.sort((a, b) => a.id - b.id);
              upcoming.sort((a, b) =>
                String(a.next_review_at ?? '').localeCompare(String(b.next_review_at ?? '')) ||
                a.id - b.id,
              );
              const ordered = [...due, ...upcoming];
              const effectiveExclude = excludeId ?? (actionRaw ? actionQuoteId : null);
              const candidate =
                (effectiveExclude ? ordered.find((q) => q.id !== effectiveExclude) : null) ??
                ordered[0] ??
                null;
              const responseBody: Record<string, unknown> = {
                quote: candidate ? structuredClone(candidate) : null,
                total: active.length,
                due_count: due.length,
                mastered_count: masteredCount,
                archived_count: archivedCount,
                retired_count: masteredCount + archivedCount,
                is_due: Boolean(candidate && !candidate.next_review_at),
              };
              if (reviewedQuote) {
                responseBody.reviewed_quote = structuredClone(reviewedQuote);
              }
              return jsonResponse(responseBody);
            }

            if (url.startsWith('/api/quotes') && method === 'GET') {
              const parsedUrl = new URL(url, 'http://bookward.test');
              const term = (parsedUrl.searchParams.get('q') ?? '').trim().toLowerCase();
              const tagFilter = (parsedUrl.searchParams.get('tag') ?? '').trim().toLowerCase();
              const reviewStateFilter = (parsedUrl.searchParams.get('review_state') ?? '').trim().toLowerCase();
              const all = items.flatMap((book) =>
                book.quotes.map((q) => ({
                  ...q,
                  review_state: q.review_state ?? 'active',
                  book_title: book.title,
                  book_author: book.author,
                })),
              );
              const filtered = all.filter((q) => {
                if (tagFilter && !(q.tags ?? []).includes(tagFilter)) return false;
                if (reviewStateFilter === 'retired') {
                  if (q.review_state !== 'mastered' && q.review_state !== 'archived') return false;
                } else if (reviewStateFilter && q.review_state !== reviewStateFilter) {
                  return false;
                }
                if (!term) return true;
                return (
                  q.quote_text.toLowerCase().includes(term) ||
                  q.note.toLowerCase().includes(term) ||
                  q.book_title.toLowerCase().includes(term) ||
                  q.book_author.toLowerCase().includes(term)
                );
              });
              return jsonResponse({
                quotes: structuredClone(filtered),
                total: filtered.length,
              });
            }

            return jsonResponse({ message: 'Unhandled mock route: ' + url }, 404);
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

  async function waitForExpr(expr: string): Promise<void> {
    const ok = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 80; i++) {
        if (${expr}) return true;
        await new Promise((r) => setTimeout(r, 25));
      }
      return Boolean(${expr});
    })()`);
    expect(ok).toBe(true);
  }

  it("supports per-book quote drawer add, validation, edit, delete, focus restoration, and cross-library search", async () => {

    const initialCounts = await session.evaluate<{
      piranesi: string | undefined;
      leftHand: string | undefined;
    }>(`(async () => {
      ${OPEN_BOOK_DETAILS}
      const toggleText = async (id) => {
        await openDetails(id);
        return document.querySelector('[data-book-quotes-toggle="' + id + '"]').textContent.trim();
      };
      return { piranesi: await toggleText(1), leftHand: await toggleText(2) };
    })()`);
    expect(initialCounts.piranesi).toContain("Quotes (1)");
    expect(initialCounts.leftHand).toContain("Quotes (0)");

    // Expand Quotes drawer on Piranesi (read 1)
    await session.openDetails(1);
    await session.evaluate(
      `document.querySelector('[data-book-quotes-toggle="1"]').click()`,
    );
    await waitForExpr(`Boolean(document.querySelector('[data-book-quote-entry="201"]'))`);

    const existingBadge = await session.evaluate<string | undefined>(
      `document.querySelector('[data-book-quote-location="201"]')?.textContent?.trim()`,
    );
    expect(existingBadge).toBe("p. 19");

    // Open Add quote form on The Left Hand of Darkness (read 2)
    await session.openDetails(2);
    await session.evaluate(
      `document.querySelector('[data-book-quotes-toggle="2"]').click()`,
    );
    await waitForExpr(`Boolean(document.querySelector('[data-add-book-quote="2"]'))`);
    await session.evaluate(
      `document.querySelector('[data-add-book-quote="2"]').click()`,
    );
    await waitForExpr(`Boolean(document.querySelector('[data-new-book-quote-form="2"]'))`);

    // Submit empty quote -> inline validation alert appears
    await session.evaluate(
      `document.querySelector('[data-save-new-book-quote="2"]').click()`,
    );
    await waitForExpr(
      `Boolean(document.querySelector('[data-new-book-quote-form="2"] [role="alert"]')?.textContent?.includes('Enter a quote'))`,
    );

    // Fill in valid quote, page location, and note, then save
    await session.evaluate(`(() => {
      const textarea = document.getElementById("new-book-quote-text-2");
      textarea.value = "Light is the left hand of darkness.";
      textarea.dispatchEvent(new Event("input", { bubbles: true }));

      const select = document.getElementById("new-book-quote-location-type-2");
      select.value = "page";
      select.dispatchEvent(new Event("change", { bubbles: true }));

      const locInput = document.getElementById("new-book-quote-location-value-2");
      locInput.value = "233";
      locInput.dispatchEvent(new Event("input", { bubbles: true }));

      const noteInput = document.getElementById("new-book-quote-note-2");
      noteInput.value = "Tormer's Lay";
      noteInput.dispatchEvent(new Event("input", { bubbles: true }));

      document.querySelector('[data-save-new-book-quote="2"]').click();
    })()`);

    await waitForExpr(`Boolean(document.querySelector('[data-book-quote-entry="301"]'))`);

    // Focus restored to Add quote button after saving
    const afterSave = await session.evaluate<{
      activeAttr: string | null | undefined;
      toggleText: string | undefined;
      badge: string | undefined;
    }>(`(() => ({
      activeAttr: document.activeElement?.getAttribute("data-add-book-quote"),
      toggleText: document.querySelector('[data-book-quotes-toggle="2"]')?.textContent?.trim(),
      badge: document.querySelector('[data-book-quote-location="301"]')?.textContent?.trim(),
    }))()`);
    expect(afterSave.activeAttr).toBe("2");
    expect(afterSave.toggleText).toContain("Quotes (1)");
    expect(afterSave.badge).toBe("p. 233");

    // Edit quote 301 inline and save
    await session.evaluate(
      `document.querySelector('[data-edit-book-quote="301"]').click()`,
    );
    await waitForExpr(`Boolean(document.querySelector('[data-edit-book-quote-form="2:301"]'))`);
    await session.evaluate(`(() => {
      const noteInput = document.getElementById("edit-book-quote-note-2-301");
      noteInput.value = "Updated reflection note";
      noteInput.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector('[data-save-edit-book-quote="301"]').click();
    })()`);
    await waitForExpr(
      `Boolean(document.querySelector('[data-book-quote-entry="301"]')?.textContent?.includes('Updated reflection note'))`,
    );
    const focusAfterEdit = await session.evaluate<string | null | undefined>(
      `document.activeElement?.getAttribute("data-edit-book-quote")`,
    );
    expect(focusAfterEdit).toBe("301");

    // Open cross-library Search quotes panel and verify Rediscover a quote card + rotation
    await session.evaluate(`document.querySelector('[data-reading-history-tools-toggle]').click()`);
    await waitForExpr(`Boolean(document.querySelector("[data-reading-history-quotes-search-toggle]"))`);
    await session.evaluate(
      `document.querySelector("[data-reading-history-quotes-search-toggle]").click()`,
    );
    await waitForExpr(`Boolean(document.querySelector("[data-quotes-search-panel]"))`);
    await waitForExpr(`document.querySelectorAll("[data-quote-search-result]").length === 2`);
    await waitForExpr(`Boolean(document.querySelector('[data-rediscover-quote-card="201"]'))`);

    const initialCard = await session.evaluate<{
      text: string | undefined;
      nextDisabled: boolean | undefined;
    }>(`(() => ({
      text: document.querySelector('[data-rediscover-quote-card="201"]')?.textContent?.trim(),
      nextDisabled: document.querySelector('[data-rediscover-quote-next]')?.hasAttribute('disabled'),
    }))()`);
    expect(initialCard.text).toContain("Rediscover a quote");
    expect(initialCard.text).toContain("The Beauty of the House is immeasurable");
    expect(initialCard.text).toContain("Piranesi");
    expect(initialCard.text).toContain("p. 19");
    expect(initialCard.nextDisabled).toBe(false);

    // Click "Show another" -> sends POST /api/quotes/resurface with { exclude_id: 201 } and rotates to quote 301
    await session.evaluate(
      `document.querySelector('[data-rediscover-quote-next]').click()`,
    );
    await waitForExpr(`Boolean(document.querySelector('[data-rediscover-quote-card="301"]'))`);
    const resurfaceRequests = await session.evaluate<
      Array<{ method: string; url: string; body: { exclude_id?: number } | null }>
    >(
      `(window.__quotesRequests || []).filter((r) => r.url.startsWith('/api/quotes/resurface'))`,
    );
    expect(
      resurfaceRequests.some(
        (r) =>
          r.method === "GET" &&
          r.url === "/api/quotes/resurface" &&
          !r.url.includes("mark_surfaced"),
      ),
    ).toBe(true);
    expect(
      resurfaceRequests.some(
        (r) =>
          r.method === "POST" &&
          r.url === "/api/quotes/resurface" &&
          r.body?.exclude_id === 201,
      ),
    ).toBe(true);

    // Search for "Le Guin" -> matches quote 301 only
    await session.evaluate(`(() => {
      const input = document.getElementById("reading-history-quotes-search");
      input.value = "Le Guin";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await waitForExpr(
      `document.querySelectorAll("[data-quote-search-result]").length === 1 && Boolean(document.querySelector('[data-quote-search-result="301"]'))`,
    );

    // Delete quote 301 from book 2 -> count returns to 0, focus restores cleanly, and single-quote disables "Show another"
    await session.evaluate(
      `document.querySelector('[data-delete-book-quote="301"]').click()`,
    );
    await waitForExpr(`!document.querySelector('[data-book-quote-entry="301"]')`);
    await waitForExpr(
      `Boolean(document.querySelector('[data-rediscover-quote-card="201"]')) && Boolean(document.querySelector('[data-rediscover-quote-next]')?.hasAttribute('disabled'))`,
    );
    const afterDelete = await session.evaluate<{
      activeAttr: string | null | undefined;
      toggleText: string | undefined;
    }>(`(() => ({
      activeAttr: document.activeElement?.getAttribute("data-add-book-quote"),
      toggleText: document.querySelector('[data-book-quotes-toggle="2"]')?.textContent?.trim(),
    }))()`);
    expect(afterDelete.activeAttr).toBe("2");
    expect(afterDelete.toggleText).toContain("Quotes (0)");

    // Open Import highlights panel, upload a Kindle file, inspect preview, and confirm import
    await session.evaluate(
      `document.querySelector("[data-reading-history-quotes-import-toggle]").click()`,
    );
    await waitForExpr(`Boolean(document.querySelector("[data-quotes-import-panel]"))`);

    await session.evaluate(`(() => {
      const input = document.querySelector("[data-quotes-import-file]");
      const dt = new DataTransfer();
      dt.items.add(new File(
        ["The Left Hand of Darkness (Ursula K. Le Guin)\\n- Your Highlight on Location 512-516\\n\\nIt is good to have an end to journey toward; but it is the journey that matters, in the end.\\n=========="],
        "My Clippings.txt",
        { type: "text/plain" },
      ));
      input.files = dt.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);

    await waitForExpr(`Boolean(document.querySelector("[data-quotes-import-preview]"))`);

    const previewText = await session.evaluate<{
      source: string | undefined;
      counts: string | undefined;
      unmatched: string | undefined;
    }>(`(() => ({
      source: document.querySelector("[data-quotes-import-source]")?.textContent?.trim(),
      counts: document.querySelector("[data-quotes-import-counts]")?.textContent?.trim(),
      unmatched: document.querySelector("[data-quotes-import-unmatched]")?.textContent?.trim(),
    }))()`);
    expect(previewText.source).toBe("Kindle My Clippings.txt");
    expect(previewText.counts).toContain("1 ready to import");
    expect(previewText.counts).toContain("1 bookmark skipped");
    expect(previewText.unmatched).toContain("Unmatched Novel");

    // Confirm import and verify quote count, Quotes drawer, and search results refresh
    await session.evaluate(
      `document.querySelector("[data-quotes-import-confirm]").click()`,
    );
    await waitForExpr(`Boolean(document.querySelector("[data-quotes-import-success]"))`);
    await waitForExpr(
      `Boolean(document.querySelector('[data-book-quotes-toggle="2"]')?.textContent?.includes("Quotes (1)"))`,
    );
    await waitForExpr(
      `Boolean(document.querySelector('[data-book-quotes-section="2"]')?.textContent?.includes("journey that matters"))`,
    );

    // Search quotes panel was still open with query "Le Guin" and should refresh to show the imported quote
    await waitForExpr(
      `Boolean(document.querySelector("[data-quotes-search-panel]")?.textContent?.includes("journey that matters"))`,
    );
  }, 60_000);

  it("supports quote theme tags, themed quote resurfacing, and persistent started-series notes", async () => {
    // Clear the previous search text so all quotes appear
    await session.evaluate(`(() => {
      const input = document.getElementById("reading-history-quotes-search");
      if (input) {
        input.value = "";
        input.dispatchEvent(new Event("input", { bubbles: true }));
      }
    })()`);

    // Add a tagged quote to book 2 (The Left Hand of Darkness)
    await session.evaluate(
      `document.querySelector('[data-add-book-quote="2"]').click()`,
    );
    await waitForExpr(`Boolean(document.querySelector('[data-new-book-quote-form="2"]'))`);

    await session.evaluate(`(() => {
      const textarea = document.getElementById("new-book-quote-text-2");
      textarea.value = "To learn which questions are unanswerable, and not to answer them.";
      textarea.dispatchEvent(new Event("input", { bubbles: true }));

      const tagsInput = document.getElementById("new-book-quote-tags-2");
      tagsInput.value = "Craft, Grief";
      tagsInput.dispatchEvent(new Event("input", { bubbles: true }));

      document.querySelector('[data-save-new-book-quote="2"]').click();
    })()`);

    await waitForExpr(
      `Boolean(document.querySelector('[data-book-quotes-section="2"]')?.textContent?.includes("unanswerable"))`,
    );

    // Theme filter chips appear in the Search quotes panel; click "grief"
    await waitForExpr(
      `Boolean(document.querySelector('[data-quotes-theme-chip="grief"]'))`,
    );
    await session.evaluate(
      `document.querySelector('[data-quotes-theme-chip="grief"]').click()`,
    );

    await waitForExpr(
      `document.querySelectorAll("[data-quote-search-result]").length === 1 && Boolean(document.querySelector("[data-quotes-search-panel]")?.textContent?.includes("unanswerable"))`,
    );

    // Rediscover card should be scoped to the "grief" theme
    const themedState = await session.evaluate<{
      rediscoverText: string;
      hadThemedResurfaceReq: boolean;
    }>(`(() => ({
      rediscoverText: document.querySelector("[data-rediscover-quote-card]")?.textContent ?? "",
      hadThemedResurfaceReq: (window.__quotesRequests || []).some(
        (r) => r.method === "GET" && r.url.includes("/api/quotes/resurface") && r.url.includes("tag=grief"),
      ),
    }))()`);
    expect(themedState.rediscoverText).toContain("unanswerable");
    expect(themedState.rediscoverText).toContain("#grief");
    expect(themedState.hadThemedResurfaceReq).toBe(true);

    // Click "All themes" to clear the theme filter cleanly
    await session.evaluate(
      `document.querySelector('[data-quotes-theme-chip=""]').click()`,
    );
    await waitForExpr(
      `document.querySelectorAll("[data-quote-search-result]").length >= 2`,
    );

    // Ensure Started series section is expanded and test inline note add, save, and clear
    await waitForExpr(
      `Boolean(document.getElementById("reading-history-started-series-toggle"))`,
    );
    await session.evaluate(`(() => {
      const toggle = document.getElementById("reading-history-started-series-toggle");
      if (toggle && toggle.getAttribute("aria-expanded") !== "true") {
        toggle.click();
      }
    })()`);
    await waitForExpr(
      `Boolean(document.querySelector('[data-started-series-note-toggle="the locked tomb"]'))`,
    );
    await session.evaluate(
      `document.querySelector('[data-started-series-note-toggle="the locked tomb"]').click()`,
    );
    await waitForExpr(
      `Boolean(document.querySelector('[data-started-series-note-input="the locked tomb"]'))`,
    );
    await session.evaluate(`(() => {
      const input = document.querySelector('[data-started-series-note-input="the locked tomb"]');
      input.value = "Re-read Gideon before starting Harrow.";
      input.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector('[data-started-series-note-save="the locked tomb"]').click();
    })()`);
    await waitForExpr(
      `Boolean(document.querySelector('[data-started-series-note-preview="the locked tomb"]')?.textContent?.includes("Re-read Gideon"))`,
    );

    // Clear the started-series note
    await session.evaluate(
      `document.querySelector('[data-started-series-note-toggle="the locked tomb"]').click()`,
    );
    await waitForExpr(
      `Boolean(document.querySelector('[data-started-series-note-clear="the locked tomb"]'))`,
    );
    await session.evaluate(
      `document.querySelector('[data-started-series-note-clear="the locked tomb"]').click()`,
    );
    await waitForExpr(
      `!document.querySelector('[data-started-series-note-preview="the locked tomb"]')`,
    );
  }, 60_000);

  async function pressFocused(selector: string): Promise<void> {
    await waitForExpr(`document.querySelector('${selector}')?.disabled === false`);
    await session.evaluate(
      `(() => { const button = document.querySelector('${selector}'); button.focus(); button.click(); })()`,
    );
  }

  it("supports spaced-repetition review actions, caught-up preview, all-retired empty state, and restore", async () => {
    // Filter to theme #grief (which has 1 active quote) so we can verify caught-up + empty + restore cleanly
    await session.evaluate(
      `document.querySelector('[data-quotes-theme-chip="grief"]').click()`,
    );
    // Earlier tests leave the book details dialog open, which traps focus.
    await session.evaluate(
      `document.querySelector('[data-book-details-close]')?.click()`,
    );
    await waitForExpr(`!document.querySelector('[data-book-details-close]')`);
    await waitForExpr(
      `Boolean(document.querySelector('[data-rediscover-quote-status]')?.textContent?.includes("1 due"))`,
    );

    // Rate "Soon" -> due count drops to 0 and caught-up banner appears with preview toggle
    await pressFocused('[data-rediscover-quote-action="soon"]');
    await waitForExpr(
      `Boolean(document.querySelector('[data-rediscover-quote-caught-up]')) && Boolean(document.querySelector('[data-rediscover-quote-status]')?.textContent?.includes("Caught up"))`,
    );
    await waitForExpr(`document.activeElement?.matches('[data-rediscover-quote-card]')`);

    // Click "Preview next scheduled quote" -> reveals quote and Archive action
    await session.evaluate(
      `document.querySelector('[data-rediscover-quote-preview-upcoming]').click()`,
    );
    await waitForExpr(
      `Boolean(document.querySelector('[data-rediscover-quote-action="archive"]'))`,
    );

    // Click "Archive" -> removes from resurfacing and shows all-retired empty state
    await pressFocused('[data-rediscover-quote-action="archive"]');
    await waitForExpr(
      `Boolean(document.querySelector('[data-rediscover-quote-empty]'))`,
    );
    await waitForExpr(`document.activeElement?.matches('[data-rediscover-quote-empty]')`);
    const emptyText = await session.evaluate<string>(
      `document.querySelector('[data-rediscover-quote-empty]')?.textContent ?? ""`,
    );
    expect(emptyText).toContain("mastered or archived");

    // Click "View archived (1)" -> filters saved quotes list to archived and shows Restore to review
    await session.evaluate(
      `document.querySelector('[data-rediscover-quote-view-archived]').click()`,
    );
    await waitForExpr(
      `Boolean(document.querySelector('[data-restore-quote]'))`,
    );

    // Click "Restore to review" -> restores quote to active resurfacing with "1 due"
    await pressFocused('[data-restore-quote]');
    await waitForExpr(
      `Boolean(document.querySelector('[data-rediscover-quote-card]')) && Boolean(document.querySelector('[data-rediscover-quote-status]')?.textContent?.includes("1 due"))`,
    );
    await waitForExpr(
      `document.activeElement?.matches('[data-quotes-review-state-chip="archived"]')`,
    );
  }, 60_000);

  it("accepts Kobo file extensions and displays Kobo source badge and parsed theme tags in import preview", async () => {
    // Ensure the Import highlights panel is open
    await session.evaluate(`(() => {
      if (!document.querySelector("[data-quotes-import-panel]")) {
        document.querySelector("[data-reading-history-quotes-import-toggle]")?.click();
      }
    })()`);
    await waitForExpr(`Boolean(document.querySelector("[data-quotes-import-file]"))`);

    const acceptAttr = await session.evaluate<string | null>(
      `document.querySelector("[data-quotes-import-file]")?.getAttribute("accept")`,
    );
    expect(acceptAttr).toContain(".txt");
    expect(acceptAttr).toContain(".csv");
    expect(acceptAttr).toContain(".sqlite");
    expect(acceptAttr).toContain(".db");
    expect(acceptAttr).toContain(".json");

    await session.evaluate(`(() => {
      const input = document.querySelector("[data-quotes-import-file]");
      const dt = new DataTransfer();
      dt.items.add(new File(
        ["SQLite format 3\\u0000"],
        "KoboReader.sqlite",
        { type: "application/x-sqlite3" },
      ));
      input.files = dt.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);

    await waitForExpr(
      `document.querySelector("[data-quotes-import-source]")?.textContent?.trim() === "Kobo SQLite"`,
    );

    const koboPreview = await session.evaluate<{
      source: string | undefined;
      tags: string | undefined;
      sample: string | undefined;
    }>(`(() => ({
      source: document.querySelector("[data-quotes-import-source]")?.textContent?.trim(),
      tags: document.querySelector("[data-quotes-import-item-tags]")?.textContent?.trim(),
      sample: document.querySelector("[data-quotes-import-sample]")?.textContent?.trim(),
    }))()`);
    expect(koboPreview.source).toBe("Kobo SQLite");
    expect(koboPreview.tags).toContain("#imagination");
    expect(koboPreview.tags).toContain("#craft");
    expect(koboPreview.sample).toContain("Ch. Chapter 1");
  }, 60_000);

  it("supports multi-file Apple Books SQLite and KOReader JSON and Markdown imports", async () => {
    await session.evaluate(`(() => {
      if (!document.querySelector("[data-quotes-import-panel]")) {
        document.querySelector("[data-reading-history-quotes-import-toggle]")?.click();
      }
    })()`);
    await waitForExpr(`Boolean(document.querySelector("[data-quotes-import-file]"))`);

    const inputAttrs = await session.evaluate<{
      accept: string | null;
      multiple: boolean;
    }>(`(() => {
      const el = document.querySelector("[data-quotes-import-file]");
      return {
        accept: el?.getAttribute("accept") ?? null,
        multiple: Boolean(el?.hasAttribute("multiple")),
      };
    })()`);
    expect(inputAttrs.multiple).toBe(true);
    expect(inputAttrs.accept).toContain(".md");

    // Paired Apple Books SQLite upload
    await session.evaluate(`(() => {
      const input = document.querySelector("[data-quotes-import-file]");
      const dt = new DataTransfer();
      dt.items.add(new File(["SQLite format 3\\u0000"], "AEAnnotation.sqlite", { type: "application/x-sqlite3" }));
      dt.items.add(new File(["SQLite format 3\\u0000"], "BKLibrary.sqlite", { type: "application/x-sqlite3" }));
      input.files = dt.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await waitForExpr(
      `document.querySelector("[data-quotes-import-source]")?.textContent?.trim() === "Apple Books SQLite"`,
    );

    // KOReader Markdown upload
    await session.evaluate(`(() => {
      const input = document.querySelector("[data-quotes-import-file]");
      const dt = new DataTransfer();
      dt.items.add(new File(["# Piranesi\\n##### Susanna Clarke\\n## Ch 1\\nQuote"], "Piranesi.md", { type: "text/markdown" }));
      input.files = dt.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await waitForExpr(
      `document.querySelector("[data-quotes-import-source]")?.textContent?.trim() === "KOReader Markdown"`,
    );

    // KOReader JSON upload
    await session.evaluate(`(() => {
      const input = document.querySelector("[data-quotes-import-file]");
      const dt = new DataTransfer();
      dt.items.add(new File(['{"title":"The Left Hand of Darkness","entries":[{"text":"Light"}]}'], "koreader.json", { type: "application/json" }));
      input.files = dt.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
    })()`);
    await waitForExpr(
      `document.querySelector("[data-quotes-import-source]")?.textContent?.trim() === "KOReader JSON"`,
    );
  }, 60_000);

  it("exports filtered quotes to Markdown and CSV and per-book quotes to Markdown", async () => {
    await session.evaluate(`(() => {
      if (!document.querySelector("#reading-history-quotes-search-panel")) {
        document.querySelector("[data-reading-history-quotes-toggle]")?.click();
      }
    })()`);
    await waitForExpr(
      `Boolean(document.querySelector("[data-quotes-export-markdown]"))`,
    );

    // Filter by query that matches nothing -> export buttons disable
    await session.evaluate(`(() => {
      const input = document.querySelector("[data-quotes-search-input]");
      input.value = "zzznomatchzzz";
      input.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await waitForExpr(
      `document.querySelector("[data-quotes-export-markdown]")?.hasAttribute("disabled") === true`,
    );
    const disabledWhenEmpty = await session.evaluate<{ md: boolean; csv: boolean }>(`(() => ({
      md: Boolean(document.querySelector("[data-quotes-export-markdown]")?.hasAttribute("disabled")),
      csv: Boolean(document.querySelector("[data-quotes-export-csv]")?.hasAttribute("disabled")),
    }))()`);
    expect(disabledWhenEmpty).toEqual({ md: true, csv: true });

    // Clear search and apply active review state filter
    await session.evaluate(`(() => {
      document.querySelector("[data-quotes-search-clear]")?.click();
    })()`);
    await waitForExpr(
      `document.querySelector("[data-quotes-export-markdown]")?.hasAttribute("disabled") === false`,
    );
    await session.evaluate(`(() => {
      document.querySelector('[data-quotes-review-state-chip="active"]')?.click();
    })()`);
    await waitForExpr(
      `document.querySelector("[data-quotes-search-summary]")?.textContent?.includes("active") === true`,
    );

    const beforeCount = await session.evaluate<number>(
      `(window.__quotesRequests || []).length`,
    );
    await session.evaluate(`(() => {
      const button = document.querySelector("[data-quotes-export-markdown]");
      const realFetch = window.fetch;
      window.fetch = async (...args) => {
        window.fetch = realFetch;
        await new Promise((r) => setTimeout(r, 100));
        return realFetch(...args);
      };
      button.focus();
      button.click();
    })()`);
    await waitForExpr(
      `(window.__quotesRequests || []).slice(${beforeCount}).some((r) => r.url.startsWith("/api/export/quotes?format=markdown"))`,
    );

    // Waiting on the download must not drop keyboard focus.
    await waitForExpr(
      `document.querySelector("[data-quotes-export-markdown]").textContent.includes("Export Markdown")`,
    );
    expect(
      await session.evaluate<boolean>(
        `document.activeElement === document.querySelector("[data-quotes-export-markdown]")`,
      ),
    ).toBe(true);

    const afterMdCount = await session.evaluate<number>(
      `(window.__quotesRequests || []).length`,
    );
    await session.evaluate(`(() => {
      document.querySelector("[data-quotes-export-csv]")?.click();
    })()`);
    await waitForExpr(
      `(window.__quotesRequests || []).slice(${afterMdCount}).some((r) => r.url.startsWith("/api/export/quotes?format=csv"))`,
    );

    const exportUrls = await session.evaluate<string[]>(
      `(window.__quotesRequests || []).slice(${beforeCount}).filter((r) => r.url.startsWith("/api/export/quotes")).map((r) => r.url)`,
    );
    expect(exportUrls).toContain(
      "/api/export/quotes?format=markdown&review_state=active",
    );
    expect(exportUrls).toContain(
      "/api/export/quotes?format=csv&review_state=active",
    );

    // Jump to book #1 Quotes drawer and trigger per-book Markdown export
    await session.evaluate(`(() => {
      document.querySelector('[data-jump-to-quote-book="1"]')?.click();
    })()`);
    await waitForExpr(
      `Boolean(document.querySelector('[data-export-book-quotes="1"]'))`,
    );

    const beforeBookCount = await session.evaluate<number>(
      `(window.__quotesRequests || []).length`,
    );
    await session.evaluate(`(() => {
      document.querySelector('[data-export-book-quotes="1"]')?.click();
    })()`);
    await waitForExpr(
      `(window.__quotesRequests || []).slice(${beforeBookCount}).some((r) => r.url === "/api/export/quotes?format=markdown&read_id=1")`,
    );
  }, 60_000);
});
