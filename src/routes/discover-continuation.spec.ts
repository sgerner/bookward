import { existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { svelte } from "@sveltejs/vite-plugin-svelte";
import tailwindcss from "@tailwindcss/vite";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { build, type Plugin, type Rollup } from "vite";
import { CdpBrowserSession } from "../lib/components/svelte-dom-test-harness";

const PROJECT_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const ROUTES_DIR = join(PROJECT_ROOT, "src/routes");

async function buildDiscoverContinuationBundle(): Promise<{ js: string; css: string }> {
  const virtualEntryId = "\0virtual:discover-continuation-entry.svelte.ts";
  const virtualPageStateId = "\0virtual:discover-continuation-state.svelte.js";
  const virtualFormsId = "\0virtual:discover-continuation-forms.js";
  const virtualNavId = "\0virtual:discover-continuation-nav.js";

  const virtualKitPlugin: Plugin = {
    name: "virtual-discover-continuation-kit-shims",
    resolveId(id) {
      if (id === "virtual:discover-continuation-entry.svelte.ts") return virtualEntryId;
      if (id === "$app/state") return virtualPageStateId;
      if (id === "$app/forms") return virtualFormsId;
      if (id === "$app/navigation") return virtualNavId;
      if (id === "#lib") return join(PROJECT_ROOT, "src/lib/index.js");
      if (id.startsWith("#lib/")) {
        const sub = id.slice("#lib/".length);
        const direct = join(PROJECT_ROOT, "src/lib", sub);
        if (existsSync(direct)) return direct;
        if (sub.endsWith(".js")) {
          const tsPath = join(PROJECT_ROOT, "src/lib", `${sub.slice(0, -3)}.ts`);
          if (existsSync(tsPath)) return tsPath;
        }
      }
      return null;
    },
    load(id) {
      if (id === virtualPageStateId) {
        return `
          export const page = $state({
            url: new URL('http://bookward.test/'),
            params: {},
            route: { id: '/' },
            status: 200,
            error: null,
            data: {},
            form: null,
            state: {},
          });
          export function setHarnessUrl(href) {
            page.url = new URL(href, 'http://bookward.test');
          }
        `;
      }
      if (id === virtualNavId) {
        return `
          import { setHarnessUrl } from '$app/state';
          export async function goto(url, opts = {}) {
            const resolved = new URL(url, window.location.href);
            const state = opts?.state ?? {};
            if (opts?.replace) {
              window.history.replaceState(state, '', resolved);
            } else {
              window.history.pushState(state, '', resolved);
            }
            setHarnessUrl(resolved.href);
          }
          export async function refreshAll() {}
        `;
      }
      if (id === virtualFormsId) {
        return `
          export function enhance(formElement, submitFn) {
            const onSubmit = async (event) => {
              if (typeof window.__handleEnhancedSubmit !== 'function') return;
              event.preventDefault();
              const submitter = event.submitter || null;
              const formData = new FormData(formElement);
              let cancelled = false;
              const callback = await submitFn({
                action: new URL(formElement.getAttribute('action') || '', 'http://bookward.test/'),
                formData,
                formElement,
                controller: new AbortController(),
                submitter,
                cancel: () => {
                  cancelled = true;
                },
              });
              if (cancelled || typeof callback !== 'function') return;
              const result = await window.__handleEnhancedSubmit({
                action: formElement.getAttribute('action') || '',
                formData,
                submitter,
              });
              await callback({
                action: new URL(formElement.getAttribute('action') || '', 'http://bookward.test/'),
                formData,
                formElement,
                result,
                update: async () => {
                  if (typeof window.__setMountedForm === 'function') {
                    window.__setMountedForm(result && 'data' in result ? result.data : null);
                  }
                },
              });
            };
            formElement.addEventListener('submit', onSubmit);
            return {
              destroy() {
                formElement.removeEventListener('submit', onSubmit);
              },
            };
          }
          export async function applyAction() {}
          export function deserialize(text) {
            return JSON.parse(text);
          }
        `;
      }
      if (id === virtualEntryId) {
        return `
          import { flushSync, mount } from 'svelte';
          import { setHarnessUrl } from '$app/state';
          import '${join(ROUTES_DIR, "layout.css")}';
          import HomePage from '${join(ROUTES_DIR, "+page.svelte")}';

          const makeBook = (id, title, status, runId = '') => ({
            id,
            title,
            author: 'Author ' + id,
            description: 'Synopsis ' + id,
            synopsis: 'Synopsis ' + id,
            reason: 'Matches speculative shelf.',
            explanation: ['Matches speculative shelf.'],
            cover_url: '',
            source_url: '',
            published_label: '2026',
            published_kind: 'year',
            genres: ['Science Fiction'],
            score: 96 - id * 0.01,
            metadata_confidence: 0.9,
            status,
            source_name: 'Feed',
            recommendation_run_id: status === 'recommended' ? runId : '',
          });

          const recommendationCalls = [];
          const telemetryCalls = [];
          let callIndex = 0;
          let customFilteredItems = null;

          window.__getCapturedCalls = () => ({
            recommendationCalls: [...recommendationCalls],
            telemetryCalls: [...telemetryCalls],
          });

          window.__setCustomFilteredItems = (items) => {
            customFilteredItems = items;
          };

          let customFetchInterceptor = null;
          window.__setFetchInterceptor = (fn) => {
            customFetchInterceptor = fn;
          };

          window.fetch = async (input, init) => {
            const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
            if (url.startsWith('/api/telemetry')) {
              const body = init?.body ? JSON.parse(String(init.body)) : {};
              telemetryCalls.push(body);
              return new Response(JSON.stringify({ ok: true }), {
                status: 200,
                headers: { 'content-type': 'application/json' },
              });
            }
            if (url.startsWith('/api/recommendations')) {
              recommendationCalls.push(url);
              if (customFetchInterceptor) {
                const intercepted = await customFetchInterceptor(url, init);
                if (intercepted) return intercepted;
              }
              const parsed = new URL(url, 'http://bookward.test');
              const search = parsed.searchParams.get('search') || '';
              if (search === 'Dune') {
                const offset = Number(parsed.searchParams.get('offset') || '0');
                if (offset === 0) {
                  const items = customFilteredItems ?? Array.from({ length: 8 }, (_, idx) =>
                    makeBook(400 + idx + 1, 'Dune Match ' + (idx + 1), 'recommended', 'run-filtered-seed-1'),
                  );
                  return new Response(
                    JSON.stringify({
                      items,
                      has_more: customFilteredItems === null,
                      recommendation_run_id: 'run-filtered-seed-1',
                    }),
                    {
                      status: 200,
                      headers: {
                        'content-type': 'application/json',
                        'x-bookward-has-more': customFilteredItems === null ? 'true' : 'false',
                        'x-bookward-recommendation-run': 'run-filtered-seed-1',
                      },
                    },
                  );
                }
                const terminalFiltered = Array.from({ length: 8 }, (_, idx) =>
                  makeBook(410 + idx + 1, 'Dune Terminal ' + (idx + 1), 'recommended', 'run-filtered-page-2'),
                );
                return new Response(
                  JSON.stringify({
                    items: terminalFiltered,
                    has_more: false,
                    recommendation_run_id: 'run-filtered-page-2',
                  }),
                  {
                    status: 200,
                    headers: {
                      'content-type': 'application/json',
                      'x-bookward-has-more': 'false',
                      'x-bookward-recommendation-run': 'run-filtered-page-2',
                    },
                  },
                );
              }

              callIndex += 1;
              if (callIndex === 1) {
                // Step 1: Mixed continuation page (recommended + saved)
                return new Response(
                  JSON.stringify({
                    items: [
                      makeBook(201, 'Mixed Recommended', 'recommended', 'run-cont-mixed'),
                      makeBook(202, 'Mixed Saved', 'saved', ''),
                    ],
                    has_more: true,
                    recommendation_run_id: 'run-cont-mixed',
                  }),
                  {
                    status: 200,
                    headers: {
                      'content-type': 'application/json',
                      'x-bookward-has-more': 'true',
                      'x-bookward-recommendation-run': 'run-cont-mixed',
                    },
                  },
                );
              }
              if (callIndex === 2) {
                // Step 2: Page without any eligible recommended exposures -> empty run ID, omits run header!
                return new Response(
                  JSON.stringify({
                    items: [
                      makeBook(203, 'Shortlist Only Slice', 'saved', ''),
                    ],
                    has_more: true,
                    recommendation_run_id: '',
                  }),
                  {
                    status: 200,
                    headers: {
                      'content-type': 'application/json',
                      'x-bookward-has-more': 'true',
                    },
                  },
                );
              }
              // Step 3: Terminal page that EXACTLY fills limit=8 -> has_more: false!
              const exactTerminal = Array.from({ length: 8 }, (_, idx) =>
                makeBook(300 + idx + 1, 'Exact Terminal ' + (idx + 1), 'recommended', 'run-cont-terminal'),
              );
              return new Response(
                JSON.stringify({
                  items: exactTerminal,
                  has_more: false,
                  recommendation_run_id: 'run-cont-terminal',
                }),
                {
                  status: 200,
                  headers: {
                    'content-type': 'application/json',
                    'x-bookward-has-more': 'false',
                    'x-bookward-recommendation-run': 'run-cont-terminal',
                  },
                },
              );
            }
            return new Response(JSON.stringify({}), {
              status: 200,
              headers: { 'content-type': 'application/json' },
            });
          };

          const buildDefaultSsrBooks = () => [
            ...Array.from({ length: 8 }, (_, idx) =>
              makeBook(
                100 + idx + 1,
                idx === 0 ? 'Dune SSR 1' : 'SSR Discover ' + (idx + 1),
                'recommended',
                'run-ssr-seed-001',
              ),
            ),
            makeBook(199, 'SSR Shortlisted', 'saved', ''),
          ];

          window.__makeBook = makeBook;

          window.__mountContinuationApp = () => {
            recommendationCalls.length = 0;
            telemetryCalls.length = 0;
            callIndex = 0;
            customFilteredItems = null;
            const state = $state({
              data: {
                user: { id: 1, username: 'reader', role: 'member', profile_id: 'default', must_change_password: false },
                recommendation_run_id: 'run-ssr-seed-001',
                books: buildDefaultSsrBooks(),
                recommendations_has_more: true,
                recommendation_genres: ['Science Fiction'],
                decisions: [],
                decisions_has_more: false,
                decision_genres: [],
                history: [],
                readCount: 10,
                backupStatus: null,
                digestReview: { requested: false, ids: [], books: [] },
                sources: [],
                profile: {
                  goodreads_url: '',
                  default_source_enabled: 1,
                  librar_url: '',
                  librar_connected: 0,
                  librarr_url: '',
                  librarr_api_key_set: false,
                  librarr_media_type: 'audiobook',
                  embedding_backend: 'local',
                  embedding_model: '',
                  embedding_url: '',
                  embedding_api_key_set: false,
                  nyt_api_key_set: false,
                  google_books_api_key_set: false,
                  source_sync_interval_hours: 24,
                },
              },
              form: null,
            });
            window.__setMountedForm = (nextForm) => {
              state.form = nextForm;
            };
            const target = document.getElementById('app');
            target.innerHTML = '';
            setHarnessUrl('http://bookward.test/');
            flushSync(() => {
              mount(HomePage, { target, props: state });
            });
          };
        `;
      }
      return null;
    },
  };

  const result = await build({
    root: PROJECT_ROOT,
    configFile: false,
    logLevel: "silent",
    plugins: [
      virtualKitPlugin,
      tailwindcss(),
      ...(svelte({
        compilerOptions: {
          runes: ({ filename }) =>
            filename.split(/[/\\]/).includes("node_modules") ? undefined : true,
        },
      }) as Plugin[]),
    ],
    build: {
      write: false,
      target: "esnext",
      minify: false,
      cssCodeSplit: false,
      rollupOptions: {
        input: "virtual:discover-continuation-entry.svelte.ts",
        output: {
          format: "iife",
          name: "__DiscoverContinuationBundle",
        },
      },
    },
  });

  const outputs = Array.isArray(result) ? result : [result];
  let js = "";
  let css = "";
  for (const output of outputs) {
    if (!("output" in output)) continue;
    for (const chunk of (output as Rollup.RollupOutput).output) {
      if (chunk.type === "chunk") {
        js += `${chunk.code}\n`;
      } else if (typeof chunk.fileName === "string" && chunk.fileName.endsWith(".css")) {
        css += `${String(chunk.source)}\n`;
      }
    }
  }
  return { js, css };
}

describe("+page.svelte Discover seed continuity across SSR, mixed, zero-exposure, and exact-limit terminal pages", () => {
  let browser: CdpBrowserSession;
  let bundle: { js: string; css: string };

  beforeAll(async () => {
    bundle = await buildDiscoverContinuationBundle();
    browser = await CdpBrowserSession.launch({ width: 1280, height: 900 });
  }, 60_000);

  afterAll(async () => {
    await browser?.close();
  });

  it("carries the SSR seed_run_id through unfiltered and filtered continuation, preserves it across zero-exposure pages, and stops on exact-limit terminal pages", async () => {
    await browser.loadBundle(bundle);

    const report = await browser.evaluate<{
      initialCardCount: number;
      initialLoadMorePresent: boolean;
      ssrCardRunIdPresent: boolean;
      mixedCardRunId: string;
      afterTerminalCardCount: number;
      afterTerminalLoadMorePresent: boolean;
      shortlistCardHasRunIdInput: boolean;
      filteredInitialCardCount: number;
      filteredAfterTerminalCount: number;
      filteredAfterTerminalLoadMorePresent: boolean;
      recommendationCalls: string[];
    }>(`(async () => {
      window.__mountContinuationApp();
      const wait = (ms = 20) => new Promise((r) => setTimeout(r, ms));
      const waitFor = async (predicate, label = 'condition', timeoutMs = 2500) => {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
          if (predicate()) return;
          await wait(15);
        }
        throw new Error('Timed out waiting for ' + label);
      };
      await wait(30);

      const findLoadMore = () =>
        Array.from(document.querySelectorAll('button')).find((b) =>
          (b.textContent || '').includes('Load more'),
        ) || null;

      const initialCardCount = document.querySelectorAll('[data-book-card]').length;
      const initialLoadMorePresent = Boolean(findLoadMore());
      const ssrRunInput = document.querySelector('[data-book-card="101"] input[name="run_id"]');
      const ssrCardRunIdPresent = Boolean(ssrRunInput && ssrRunInput.value === 'run-ssr-seed-001');

      // 1. Load more -> mixed page (201 recommended + 202 saved)
      findLoadMore().click();
      await waitFor(() => Boolean(document.querySelector('[data-book-card="201"]')), 'mixed page');
      const mixedRunInput = document.querySelector('[data-book-card="201"] input[name="run_id"]');
      const mixedCardRunId = mixedRunInput ? mixedRunInput.value : '';

      // 2. Load more -> zero-eligible-exposure page (203 saved only, recommendation_run_id: '')
      findLoadMore().click();
      await waitFor(() => window.__getCapturedCalls().recommendationCalls.length === 2, 'zero-exposure page');
      await wait(30);

      // 3. Load more -> terminal page that EXACTLY fills limit=8 (301..308 recommended, has_more: false)
      findLoadMore().click();
      await waitFor(() => Boolean(document.querySelector('[data-book-card="308"]')), 'exact-limit terminal page');
      await wait(30);
      const afterTerminalCardCount = document.querySelectorAll('[data-book-card]').length;
      const afterTerminalLoadMorePresent = Boolean(findLoadMore());

      // Check Shortlist cards never render hidden run_id inputs even after mixed/zero-exposure pages
      const shortlistNav = Array.from(document.querySelectorAll('button')).find(
        (btn) => (btn.textContent || '').includes('Shortlist'),
      );
      shortlistNav.click();
      await waitFor(() => Boolean(document.querySelector('[data-book-card="202"]')), 'shortlist view');
      const shortlistCardHasRunIdInput = Boolean(
        document.querySelector('[data-book-card="202"] input[name="run_id"]'),
      );

      // Switch back to Discover and enter filtered search "Dune"
      const discoverNav = Array.from(document.querySelectorAll('button')).find(
        (btn) => (btn.textContent || '').trim() === 'Discover' || (btn.textContent || '').includes('Discover'),
      );
      discoverNav.click();
      await waitFor(() => Boolean(document.querySelector('input[aria-label="Search recommendations"]')), 'discover search');
      const searchInput = document.querySelector('input[aria-label="Search recommendations"]');
      searchInput.value = 'Dune';
      searchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await waitFor(() => Boolean(document.querySelector('[data-book-card="408"]')), 'filtered initial Dune page');
      const filteredInitialCardCount = document.querySelectorAll('[data-book-card]').length;

      // Filtered Load more -> exact-limit terminal page (411..418, has_more: false)
      findLoadMore().click();
      await waitFor(() => Boolean(document.querySelector('[data-book-card="418"]')), 'filtered terminal Dune page');
      await wait(30);
      const filteredAfterTerminalCount = document.querySelectorAll('[data-book-card]').length;
      const filteredAfterTerminalLoadMorePresent = Boolean(findLoadMore());

      return {
        initialCardCount,
        initialLoadMorePresent,
        ssrCardRunIdPresent,
        mixedCardRunId,
        afterTerminalCardCount,
        afterTerminalLoadMorePresent,
        shortlistCardHasRunIdInput,
        filteredInitialCardCount,
        filteredAfterTerminalCount,
        filteredAfterTerminalLoadMorePresent,
        recommendationCalls: window.__getCapturedCalls().recommendationCalls,
      };
    })()`);

    expect(report.initialCardCount).toBe(8);
    expect(report.initialLoadMorePresent).toBe(true);
    expect(report.ssrCardRunIdPresent).toBe(true);
    expect(report.mixedCardRunId).toBe("run-cont-mixed");
    // 8 SSR recommended + 1 mixed recommended + 8 terminal recommended = 17 Discover cards
    expect(report.afterTerminalCardCount).toBe(17);
    expect(report.afterTerminalLoadMorePresent).toBe(false);
    expect(report.shortlistCardHasRunIdInput).toBe(false);
    expect(report.filteredInitialCardCount).toBe(8);
    expect(report.filteredAfterTerminalCount).toBe(16);
    expect(report.filteredAfterTerminalLoadMorePresent).toBe(false);

    expect(report.recommendationCalls).toEqual([
      "/api/recommendations?status=recommended&limit=8&offset=8&seed_run_id=run-ssr-seed-001",
      "/api/recommendations?status=recommended&limit=8&offset=10&seed_run_id=run-ssr-seed-001",
      "/api/recommendations?status=recommended&limit=8&offset=11&seed_run_id=run-ssr-seed-001",
      "/api/recommendations?status=recommended&limit=8&offset=0&seed_run_id=run-ssr-seed-001&search=Dune",
      "/api/recommendations?status=recommended&limit=8&offset=8&seed_run_id=run-filtered-seed-1&search=Dune",
    ]);
  }, 60_000);

  it("restores slice-specific run IDs without cross-filter leakage when Undoing after switching filters", async () => {
    await browser.loadBundle(bundle);

    const report = await browser.evaluate<{
      sharedCardUndoneInUnfilteredRunId: string | null;
      filteredOnlyCardUndoneInUnfilteredRunId: string | null;
      unfilteredCardUndoneInFilteredRunId: string | null;
      unfilteredCardBackInUnfilteredRunId: string | null;
      duringOptimisticUndoRunId: string | null;
      afterUndoCommitRunId: string | null;
      submittedSaveRunIds: Array<{ id: number; runId: string | null }>;
    }>(`(async () => {
      let nextDecisionId = 500;
      let holdUndoCommit = null;
      let pauseNextUndo = false;
      const submittedSaveRunIds = [];
      window.__handleEnhancedSubmit = async ({ action, formData }) => {
        if (action.includes('undoDecision')) {
          if (pauseNextUndo) {
            pauseNextUndo = false;
            await new Promise((resolve) => {
              holdUndoCommit = resolve;
            });
          }
          const ids = formData.getAll('id').map((raw) => Number(raw));
          return {
            type: 'success',
            status: 200,
            data: {
              message: 'Decision undone.',
              delta: {
                books: ids.map((id) => ({ id, status: 'recommended' })),
              },
            },
          };
        }
        const id = Number(formData.get('id'));
        const status = String(formData.get('status') || 'saved');
        const runId = formData.get('run_id');
        submittedSaveRunIds.push({ id, runId: runId === null ? null : String(runId) });
        const decisionId = ++nextDecisionId;
        return {
          type: 'success',
          status: 200,
          data: {
            message: 'Book added to your shortlist.',
            undo_id: decisionId,
            id,
            undo_label: 'shortlisting this book',
            delta: {
              books: [{ id, status }],
            },
          },
        };
      };

      window.__mountContinuationApp();
      // Configure Filtered "Dune" slice to contain BOTH shared SSR book 101 ('Dune SSR 1') and filtered-only book 401 ('Dune Match 1')
      window.__setCustomFilteredItems([
        window.__makeBook(101, 'Dune SSR 1', 'recommended', 'run-filtered-seed-1'),
        { ...window.__makeBook(401, 'Dune Match 1', 'recommended', 'run-filtered-seed-1'), score: 95.5 },
      ]);

      const wait = (ms = 20) => new Promise((r) => setTimeout(r, ms));
      const waitFor = async (predicate, label = 'condition', timeoutMs = 2500) => {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
          if (predicate()) return;
          await wait(15);
        }
        throw new Error('Timed out waiting for ' + label);
      };
      await wait(30);

      const getCardRunId = (bookId) => {
        const input = document.querySelector('[data-book-card="' + bookId + '"] input[name="run_id"]');
        return input ? input.value : null;
      };
      const clickSaveOnCard = (bookId) => {
        const btn = document.querySelector('[data-book-card="' + bookId + '"] [data-card-action="save"]');
        if (!btn) throw new Error('Missing save button for book ' + bookId);
        btn.click();
      };
      const clickLatestUndo = () => {
        const undoButtons = Array.from(document.querySelectorAll('[data-undo-button]'));
        const btn = undoButtons[undoButtons.length - 1];
        if (!btn) throw new Error('Missing Undo button');
        btn.click();
      };

      const searchInput = document.querySelector('input[aria-label="Search recommendations"]');

      // Direction 1: Triage in Filtered ('Dune') -> switch back to Unfiltered -> Undo
      searchInput.value = 'Dune';
      searchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await waitFor(() => Boolean(document.querySelector('[data-book-card="401"]')), 'filtered Dune slice');

      // Save filtered-only card 401 in Filtered view, switch to Unfiltered, and Undo
      clickSaveOnCard(401);
      await waitFor(() => !document.querySelector('[data-book-card="401"]'), '401 removed after save');
      searchInput.value = '';
      searchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await waitFor(() => Boolean(document.querySelector('[data-book-card="102"]')), 'unfiltered view after 401 save');
      clickLatestUndo();
      await waitFor(() => Boolean(document.querySelector('[data-book-card="401"]')), '401 restored in unfiltered');
      const filteredOnlyCardUndoneInUnfilteredRunId = getCardRunId(401);

      // Re-enter Filtered ('Dune'), save shared card 101 in Filtered view, switch to Unfiltered, and Undo
      searchInput.value = 'Dune';
      searchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await waitFor(() => getCardRunId(101) === 'run-filtered-seed-1', '101 in filtered Dune slice');
      clickSaveOnCard(101);
      await waitFor(() => !document.querySelector('[data-book-card="101"]'), '101 removed after filtered save');
      searchInput.value = '';
      searchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await waitFor(() => Boolean(document.querySelector('[data-book-card="102"]')), 'unfiltered view after 101 save');
      clickLatestUndo();
      await waitFor(() => Boolean(document.querySelector('[data-book-card="101"]')), '101 restored in unfiltered');
      const sharedCardUndoneInUnfilteredRunId = getCardRunId(101);

      // Direction 2: Triage 101 in Unfiltered -> switch to Filtered ('Dune', where 101 was saved so server omits it) -> Undo
      window.__setCustomFilteredItems([
        { ...window.__makeBook(401, 'Dune Match 1', 'recommended', 'run-filtered-seed-1'), score: 95.5 },
      ]);
      clickSaveOnCard(101);
      await waitFor(() => !document.querySelector('[data-book-card="101"]'), '101 removed in unfiltered');
      searchInput.value = 'Dune';
      searchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await waitFor(
        () => getCardRunId(401) === 'run-filtered-seed-1' && !document.querySelector('[data-book-card="102"]'),
        'filtered Dune loaded without 101',
      );
      clickLatestUndo();
      await waitFor(() => Boolean(document.querySelector('[data-book-card="101"]')), '101 restored into active Dune filter');
      const unfilteredCardUndoneInFilteredRunId = getCardRunId(101);

      // Clear search back to Unfiltered: 101 still carries its original unfiltered run ID!
      searchInput.value = '';
      searchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await waitFor(() => Boolean(document.querySelector('[data-book-card="102"]')), 'back to unfiltered');
      const unfilteredCardBackInUnfilteredRunId = getCardRunId(101);

      // Direction 3: Stale cached /api/recommendations response arriving during optimistic Undo restoration
      clickSaveOnCard(101);
      await waitFor(() => !document.querySelector('[data-book-card="101"]'), '101 removed before stale-cache Undo');

      let releaseStaleFetch = null;
      let staleFetchStarted = false;
      window.__setFetchInterceptor(async (url) => {
        if (url.includes('search=Dune')) {
          staleFetchStarted = true;
          await new Promise((resolve) => {
            releaseStaleFetch = resolve;
          });
          return new Response(
            JSON.stringify({
              items: [
                window.__makeBook(101, 'Dune SSR 1', 'recommended', 'run-stale-cached-999'),
                { ...window.__makeBook(401, 'Dune Match 1', 'recommended', 'run-filtered-fresh-2'), score: 95.5 },
              ],
              has_more: false,
              recommendation_run_id: 'run-filtered-fresh-2',
            }),
            {
              status: 200,
              headers: {
                'content-type': 'application/json',
                'x-bookward-has-more': 'false',
                'x-bookward-recommendation-run': 'run-filtered-fresh-2',
              },
            },
          );
        }
        return null;
      });

      // Start filtered fetch while 101 is still 'saved' (so request carries exclude_ids containing 101)
      searchInput.value = 'Dune';
      searchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await waitFor(() => staleFetchStarted, 'stale cached Dune fetch started');

      // Click Undo while undoDecision is held open (optimistic Undo in flight)
      pauseNextUndo = true;
      clickLatestUndo();
      await waitFor(() => holdUndoCommit !== null, 'optimistic Undo in flight');

      // Deliver the stale cached response (containing 101 with run-stale-cached-999) DURING optimistic Undo
      releaseStaleFetch();
      await waitFor(() => getCardRunId(401) === 'run-filtered-fresh-2', 'stale cached response processed');
      const duringOptimisticUndoRunId = getCardRunId(101);

      // Now let Undo commit and switch back to Unfiltered: 101 keeps run-ssr-seed-001, never run-stale-cached-999
      holdUndoCommit();
      await wait(30);
      window.__setFetchInterceptor(null);
      searchInput.value = '';
      searchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await waitFor(() => Boolean(document.querySelector('[data-book-card="102"]')), 'unfiltered after stale-cache Undo');
      const afterUndoCommitRunId = getCardRunId(101);

      return {
        sharedCardUndoneInUnfilteredRunId,
        filteredOnlyCardUndoneInUnfilteredRunId,
        unfilteredCardUndoneInFilteredRunId,
        unfilteredCardBackInUnfilteredRunId,
        duringOptimisticUndoRunId,
        afterUndoCommitRunId,
        submittedSaveRunIds,
      };
    })()`);

    expect(report.submittedSaveRunIds).toEqual([
      { id: 401, runId: "run-filtered-seed-1" },
      { id: 101, runId: "run-filtered-seed-1" },
      { id: 101, runId: "run-ssr-seed-001" },
      { id: 101, runId: "run-ssr-seed-001" },
    ]);
    expect(report.sharedCardUndoneInUnfilteredRunId).toBe("run-ssr-seed-001");
    expect(report.filteredOnlyCardUndoneInUnfilteredRunId).toBeNull();
    expect(report.unfilteredCardUndoneInFilteredRunId).toBeNull();
    expect(report.unfilteredCardBackInUnfilteredRunId).toBe("run-ssr-seed-001");
    expect(report.duringOptimisticUndoRunId).toBeNull();
    expect(report.afterUndoCommitRunId).toBe("run-ssr-seed-001");
  }, 60_000);
});
