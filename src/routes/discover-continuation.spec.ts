import { existsSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { build, type Plugin } from "vite";
import {
  CdpBrowserSession,
  createTestBuildPlugins,
} from "../lib/components/svelte-dom-test-harness";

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
          export async function refreshAll() {
            if (typeof window.__onRefreshAll === 'function') {
              await window.__onRefreshAll();
            }
          }
        `;
      }
      if (id === virtualFormsId) {
        return `
          // Mirrors SvelteKit: an attachment factory, or the deprecated action form.
          export function enhance(formOrSubmit, submit) {
            if (typeof formOrSubmit === 'object') return enhanceForm(formOrSubmit, submit);
            return (form) => enhanceForm(form, formOrSubmit).destroy;
          }
          function enhanceForm(formElement, submitFn) {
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
            if (url.startsWith('/api/jobs')) {
              if (customFetchInterceptor) {
                const intercepted = await customFetchInterceptor(url, init);
                if (intercepted) return intercepted;
              }
              return new Response(JSON.stringify({ jobs: [], has_active: false }), {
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

          window.__mountContinuationApp = (customOptions = {}) => {
            recommendationCalls.length = 0;
            telemetryCalls.length = 0;
            callIndex = 0;
            customFilteredItems = null;
            const defaultProfile = {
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
              ...(customOptions?.profile || {}),
            };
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
                profile: defaultProfile,
                ...(customOptions?.data || {}),
              },
              form: null,
            });
            window.__setMountedForm = (nextForm) => {
              state.form = nextForm;
            };
            window.__mutateMountedData = (patch) => {
              state.data = { ...state.data, ...patch };
            };
            const initialHref = customOptions?.url || 'http://bookward.test/';
            window.history.replaceState({}, '', initialHref);
            const target = document.getElementById('app');
            target.innerHTML = '';
            setHarnessUrl(initialHref);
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
      ...createTestBuildPlugins({ rootDir: PROJECT_ROOT }),
    ],
    build: {
      write: false,
      target: "esnext",
      minify: false,
      cssCodeSplit: false,
      rolldownOptions: {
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
    for (const chunk of output.output) {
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
      const toggle = document.querySelector('[aria-controls="discover-filters"]');
      const panel = document.getElementById('discover-filters');
      if (!panel.inert || searchInput.getClientRects().length || toggle.ariaExpanded !== 'false') {
        throw new Error('Discover should start with search and filters collapsed');
      }
      toggle.click();
      await waitFor(() => toggle.ariaExpanded === 'true' && !panel.inert && searchInput.offsetHeight > 0, 'open filters');
      searchInput.value = 'Dune';
      searchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await waitFor(() => Boolean(document.querySelector('[data-book-card="408"]')), 'filtered initial Dune page');
      toggle.click();
      await waitFor(() => panel.inert && !searchInput.getClientRects().length, 'close filters');
      if (searchInput.value !== 'Dune' || toggle.ariaExpanded !== 'false') {
        throw new Error('Closing filters should preserve the search');
      }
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

  it("gates threshold digest previews, starts a tracked session on View all, guards filtered Past Decisions Undo offsets, and keeps filtered Discover cards without flashing unfiltered cards during refresh errors", async () => {
    await browser.loadBundle(bundle);

    const report = await browser.evaluate<{
      digestEmptyHeading: string;
      digestHasFooter: boolean;
      digestLiveStatus: string;
      digestCallsCount: number;
      digestTelemetryCount: number;
      afterViewAllSearch: string;
      afterViewAllCards: number;
      afterViewAllHasLoadMore: boolean;
      afterViewAllFirstRunId: string | null;
      afterViewAllCall: string;
      undoneRomanceInFilteredDecisions: boolean;
      filteredDecisionCountAfterUndo: number;
      decisionsLoadMoreUrl: string;
      updatingNoticeShownDuringRefresh: boolean;
      cardsDuringRefresh: number[];
      cardsAfterRefreshError: number[];
      errorAlertVisible: boolean;
      everFlashedRomanceCard: boolean;
      cardsAfterRetrySuccess: number[];
    }>(`(async () => {
      const wait = (ms = 20) => new Promise((r) => setTimeout(r, ms));
      const waitFor = async (predicate, label = 'condition', timeoutMs = 3500) => {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
          if (predicate()) return;
          await wait(15);
        }
        throw new Error('Timed out waiting for ' + label);
      };

      // --- Part 1: Threshold digest preview (/?view=discover&digest=1) with all candidates below minimum_score ---
      window.__setFetchInterceptor(async (url) => {
        if (url === '/api/recommendations?status=recommended&limit=24&offset=0') {
          const tracked = Array.from({ length: 8 }, (_, idx) =>
            window.__makeBook(10 + idx + 1, 'Tracked After View All ' + (idx + 1), 'recommended', 'run-view-all-1'),
          );
          return new Response(
            JSON.stringify({
              items: tracked,
              has_more: true,
              recommendation_run_id: 'run-view-all-1',
            }),
            {
              status: 200,
              headers: {
                'content-type': 'application/json',
                'x-bookward-has-more': 'true',
                'x-bookward-recommendation-run': 'run-view-all-1',
              },
            },
          );
        }
        return null;
      });

      const belowThresholdBooks = Array.from({ length: 8 }, (_, idx) => ({
        ...window.__makeBook(10 + idx + 1, 'Below Threshold ' + (idx + 1), 'recommended', ''),
        score: 78 - idx,
      }));

      window.__mountContinuationApp({
        url: 'http://bookward.test/?view=discover&digest=1',
        data: {
          recommendation_run_id: '',
          hydrated: { discover: true, saved: true, decisions: true, history: true },
          books: belowThresholdBooks,
          recommendations_has_more: true,
        },
        profile: {
          digest: {
            enabled: true,
            minimum_score: 90,
            cadence_days: 7,
            max_books: 5,
          },
        },
      });

      await wait(220);
      const digestEmptyHeading = (document.querySelector('main h2')?.textContent || '').trim();
      const digestHasFooter = Boolean(
        document.querySelector('[data-pagination-footer]') ||
          Array.from(document.querySelectorAll('button')).some((b) => (b.textContent || '').includes('Load more')),
      );
      const digestSearchInput = document.querySelector('input[aria-label="Search recommendations"]');
      digestSearchInput.value = 'zzz';
      digestSearchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await wait(20);
      digestSearchInput.value = '';
      digestSearchInput.dispatchEvent(new Event('input', { bubbles: true }));
      await waitFor(
        () =>
          Array.from(document.querySelectorAll('[role="status"]')).some((el) =>
            (el.textContent || '').includes('No digest picks yet.'),
          ),
        'No digest picks yet live status announcement',
      );
      const digestLiveStatus = Array.from(document.querySelectorAll('[role="status"]'))
        .map((el) => (el.textContent || '').trim())
        .filter(Boolean)
        .join(' | ');
      const digestCaptured = window.__getCapturedCalls();
      const digestCallsCount = digestCaptured.recommendationCalls.length;
      const digestTelemetryCount = digestCaptured.telemetryCalls.length;

      // Click View all -> exits threshold mode, restores Load more, and starts a tracked Discover session
      const viewAllBtn = Array.from(document.querySelectorAll('button')).find(
        (b) => (b.textContent || '').trim() === 'View all',
      );
      if (!viewAllBtn) throw new Error('Missing View all button');
      viewAllBtn.click();

      await waitFor(
        () =>
          document.querySelectorAll('[data-book-card]').length === 8 &&
          Boolean(document.querySelector('[data-book-card="11"] input[name="run_id"]')),
        'View all tracked Discover session',
      );
      const afterViewAllSearch = window.location.search;
      const afterViewAllCards = document.querySelectorAll('[data-book-card]').length;
      const afterViewAllHasLoadMore = Array.from(document.querySelectorAll('button')).some((b) =>
        (b.textContent || '').includes('Load more'),
      );
      const afterViewAllFirstRunId =
        document.querySelector('[data-book-card="11"] input[name="run_id"]')?.getAttribute('value') || null;
      const afterViewAllCall = window.__getCapturedCalls().recommendationCalls[0] || '';

      // --- Part 2: Undoing a non-matching Romance book into filtered Past Decisions (Science Fiction) ---
      let decisionsLoadMoreUrl = '';
      window.__handleEnhancedSubmit = async ({ action, formData }) => {
        if (action.includes('undoDecision')) {
          const ids = formData.getAll('id').map((raw) => Number(raw));
          return {
            type: 'success',
            status: 200,
            data: {
              message: 'Decision undone.',
              delta: {
                books: ids.map((id) => ({ id, status: 'rejected' })),
              },
            },
          };
        }
        const id = Number(formData.get('id'));
        const status = String(formData.get('status') || 'saved');
        return {
          type: 'success',
          status: 200,
          data: {
            message: 'Book added to your shortlist.',
            undo_id: 9001,
            id,
            undo_label: 'shortlisting this book',
            delta: {
              books: [{ id, status }],
            },
          },
        };
      };

      window.__setFetchInterceptor(async (url) => {
        if (url.includes('status=decisions') && url.includes('genre=Science+Fiction')) {
          const parsed = new URL(url, 'http://bookward.test');
          const offset = Number(parsed.searchParams.get('offset') || '0');
          if (offset === 0) {
            const page1 = Array.from({ length: 24 }, (_, idx) => ({
              ...window.__makeBook(800 + idx + 1, 'SciFi Decision ' + (idx + 1), 'rejected', ''),
              genres: ['Science Fiction'],
            }));
            return new Response(
              JSON.stringify({ items: page1, has_more: true, recommendation_run_id: '' }),
              {
                status: 200,
                headers: { 'content-type': 'application/json', 'x-bookward-has-more': 'true' },
              },
            );
          }
          decisionsLoadMoreUrl = url;
          return new Response(
            JSON.stringify({
              items: [
                {
                  ...window.__makeBook(825, 'SciFi Decision 25', 'rejected', ''),
                  genres: ['Science Fiction'],
                },
              ],
              has_more: false,
              recommendation_run_id: '',
            }),
            {
              status: 200,
              headers: { 'content-type': 'application/json', 'x-bookward-has-more': 'false' },
            },
          );
        }
        return null;
      });

      const romanceDecision = {
        ...window.__makeBook(901, 'Velvet Harbor Romance', 'rejected', ''),
        genres: ['Romance'],
      };
      window.__mountContinuationApp({
        url: 'http://bookward.test/?view=decisions',
        data: {
          recommendation_run_id: '',
          hydrated: { discover: false, saved: true, decisions: true, history: true },
          books: [],
          recommendations_has_more: false,
          decisions: [romanceDecision],
          decisions_has_more: true,
          decision_genres: ['Romance', 'Science Fiction'],
        },
      });
      await waitFor(() => Boolean(document.querySelector('[data-book-card="901"]')), 'initial Romance decision');

      // Shortlist Romance book 901 so its Undo banner restores { id: 901, status: 'rejected' }
      document.querySelector('[data-book-card="901"] [data-card-action="save"]').click();
      await waitFor(() => Boolean(document.querySelector('[data-undo-button]')), 'Undo banner for 901');

      // Filter Past Decisions by genre "Science Fiction" -> loads 24 SciFi decisions with has_more=true
      const decisionsGenreSelect = Array.from(document.querySelectorAll('select')).find((sel) =>
        Array.from(sel.options).some((opt) => opt.value === 'Science Fiction'),
      );
      decisionsGenreSelect.value = 'Science Fiction';
      decisionsGenreSelect.dispatchEvent(new Event('change', { bubbles: true }));
      await waitFor(() => Boolean(document.querySelector('[data-book-card="824"]')), '24 SciFi decisions loaded');

      // Click Undo -> restores Romance book 901 to rejected, which MUST stay excluded from Science Fiction slice & offset
      document.querySelector('[data-undo-button]').click();
      await waitFor(() => !document.querySelector('[data-undo-button]'), 'Undo committed');
      await wait(30);

      const undoneRomanceInFilteredDecisions = Boolean(document.querySelector('[data-book-card="901"]'));
      const filteredDecisionCountAfterUndo = document.querySelectorAll('[data-book-card]').length;

      const loadMoreDecisionsBtn = Array.from(document.querySelectorAll('button')).find((b) =>
        (b.textContent || '').includes('Load more decisions'),
      );
      loadMoreDecisionsBtn.click();
      await waitFor(() => Boolean(document.querySelector('[data-book-card="825"]')), 'SciFi Decision 25 loaded');

      // --- Part 3: Refreshing Discover under active genre filter keeps matching cards, shows updating notice, and never flashes unfiltered cards on error ---
      const SCORE_JOB_ID = '11111111-1111-4111-8111-111111111111';
      let releaseRefreshRun = null;
      let refreshAttempt = 0;

      window.__onRefreshAll = async () => {
        window.__mutateMountedData({
          books: Array.from({ length: 8 }, (_, idx) => ({
            ...window.__makeBook(500 + idx + 1, 'Romance Unfiltered ' + (idx + 1), 'recommended', ''),
            genres: ['Romance'],
          })),
          recommendation_run_id: '',
          recommendations_has_more: true,
        });
      };

      window.__handleEnhancedSubmit = async ({ formData }) => {
        const id = Number(formData.get('id'));
        const status = String(formData.get('status') || 'saved');
        return {
          type: 'success',
          status: 200,
          data: {
            message: 'Saved.',
            job_id: SCORE_JOB_ID,
            delta: {
              books: [{ id, status }],
            },
          },
        };
      };

      window.__setFetchInterceptor(async (url) => {
        if (url.startsWith('/api/jobs/')) {
          return new Response(
            JSON.stringify({
              id: SCORE_JOB_ID,
              kind: 'score',
              status: 'complete',
              result: { scored: 8 },
            }),
            { status: 200, headers: { 'content-type': 'application/json' } },
          );
        }
        if (url.includes('genre=Science+Fiction')) {
          const items =
            refreshAttempt === 0
              ? [
                  { ...window.__makeBook(601, 'SciFi Filtered 1', 'recommended', 'run-scifi-init'), genres: ['Science Fiction'] },
                  { ...window.__makeBook(602, 'SciFi Filtered 2', 'recommended', 'run-scifi-init'), genres: ['Science Fiction'] },
                ]
              : [
                  { ...window.__makeBook(601, 'SciFi Filtered 1', 'recommended', 'run-scifi-fresh'), genres: ['Science Fiction'] },
                  { ...window.__makeBook(603, 'SciFi Filtered 3', 'recommended', 'run-scifi-fresh'), genres: ['Science Fiction'] },
                ];
          return new Response(
            JSON.stringify({
              items,
              has_more: false,
              recommendation_run_id: refreshAttempt === 0 ? 'run-scifi-init' : 'run-scifi-fresh',
            }),
            {
              status: 200,
              headers: {
                'content-type': 'application/json',
                'x-bookward-has-more': 'false',
                'x-bookward-recommendation-run': refreshAttempt === 0 ? 'run-scifi-init' : 'run-scifi-fresh',
              },
            },
          );
        }
        if (url === '/api/recommendations?status=recommended&limit=24&offset=0') {
          refreshAttempt += 1;
          if (refreshAttempt === 1) {
            await new Promise((resolve) => {
              releaseRefreshRun = resolve;
            });
            return new Response(
              JSON.stringify({ detail: 'Temporary upstream failure' }),
              { status: 503, headers: { 'content-type': 'application/json' } },
            );
          }
          return new Response(
            JSON.stringify({
              items: Array.from({ length: 8 }, (_, idx) => ({
                ...window.__makeBook(500 + idx + 1, 'Romance Unfiltered ' + (idx + 1), 'recommended', 'run-refresh-2'),
                genres: ['Romance'],
              })),
              has_more: true,
              recommendation_run_id: 'run-refresh-2',
            }),
            {
              status: 200,
              headers: {
                'content-type': 'application/json',
                'x-bookward-has-more': 'true',
                'x-bookward-recommendation-run': 'run-refresh-2',
              },
            },
          );
        }
        return null;
      });

      const romanceSsrBooks = Array.from({ length: 8 }, (_, idx) => ({
        ...window.__makeBook(500 + idx + 1, 'Romance Unfiltered ' + (idx + 1), 'recommended', 'run-ssr-romance'),
        genres: ['Romance'],
      }));
      window.__mountContinuationApp({
        url: 'http://bookward.test/?view=discover',
        data: {
          recommendation_run_id: 'run-ssr-romance',
          hydrated: { discover: true, saved: true, decisions: true, history: true },
          books: romanceSsrBooks,
          recommendations_has_more: true,
          recommendation_genres: ['Romance', 'Science Fiction'],
        },
      });
      await waitFor(() => Boolean(document.querySelector('[data-book-card="501"]')), 'initial Discover loaded');

      const discoverGenreSelect = Array.from(document.querySelectorAll('select')).find((sel) =>
        Array.from(sel.options).some((opt) => opt.value === 'Science Fiction'),
      );
      discoverGenreSelect.value = 'Science Fiction';
      discoverGenreSelect.dispatchEvent(new Event('change', { bubbles: true }));
      await waitFor(
        () =>
          Boolean(document.querySelector('[data-book-card="601"]')) &&
          !document.querySelector('[data-book-card="501"]'),
        'Science Fiction filter active',
      );

      let everFlashedRomanceCard = false;
      const checkNoRomanceFlash = () => {
        for (let id = 501; id <= 508; id += 1) {
          if (document.querySelector('[data-book-card="' + id + '"]')) {
            everFlashedRomanceCard = true;
          }
        }
      };
      const observer = new MutationObserver(checkNoRomanceFlash);
      observer.observe(document.body, { childList: true, subtree: true });

      // Save card 602, which completes SCORE_JOB_ID and triggers refreshDiscoverWorkspace while card 601 remains
      document.querySelector('[data-book-card="602"] [data-card-action="save"]').click();
      await waitFor(() => releaseRefreshRun !== null, 'Discover refresh session started');
      await wait(25);
      checkNoRomanceFlash();

      const updatingNoticeShownDuringRefresh = (document.body.textContent || '').includes(
        'Updating recommendations…',
      );
      const cardsDuringRefresh = Array.from(document.querySelectorAll('[data-book-card]')).map((el) =>
        Number(el.getAttribute('data-book-card')),
      );

      // Fail the refresh run -> matching card 601 stays, error alert shows, zero Romance cards flash
      releaseRefreshRun();
      await waitFor(
        () => (document.body.textContent || '').includes('Temporary upstream failure'),
        'refresh error alert rendered',
      );
      await wait(30);
      checkNoRomanceFlash();

      const cardsAfterRefreshError = Array.from(document.querySelectorAll('[data-book-card]')).map((el) =>
        Number(el.getAttribute('data-book-card')),
      );
      const errorAlertVisible = (document.body.textContent || '').includes('Temporary upstream failure');

      // Click Try again -> refresh succeeds and reloads filtered Science Fiction slice (601, 603)
      const tryAgainBtn = Array.from(document.querySelectorAll('button')).find(
        (b) => (b.textContent || '').includes('Try again'),
      );
      tryAgainBtn.click();
      await waitFor(() => Boolean(document.querySelector('[data-book-card="603"]')), 'fresh filtered SciFi cards loaded');
      checkNoRomanceFlash();
      observer.disconnect();

      const cardsAfterRetrySuccess = Array.from(document.querySelectorAll('[data-book-card]')).map((el) =>
        Number(el.getAttribute('data-book-card')),
      );

      window.__onRefreshAll = null;
      window.__setFetchInterceptor(null);

      return {
        digestEmptyHeading,
        digestHasFooter,
        digestLiveStatus,
        digestCallsCount,
        digestTelemetryCount,
        afterViewAllSearch,
        afterViewAllCards,
        afterViewAllHasLoadMore,
        afterViewAllFirstRunId,
        afterViewAllCall,
        undoneRomanceInFilteredDecisions,
        filteredDecisionCountAfterUndo,
        decisionsLoadMoreUrl,
        updatingNoticeShownDuringRefresh,
        cardsDuringRefresh,
        cardsAfterRefreshError,
        errorAlertVisible,
        everFlashedRomanceCard,
        cardsAfterRetrySuccess,
      };
    })()`);

    expect(report.digestEmptyHeading).toBe("No digest picks yet");
    expect(report.digestHasFooter).toBe(false);
    expect(report.digestLiveStatus).toContain("No digest picks yet.");
    expect(report.digestCallsCount).toBe(0);
    expect(report.digestTelemetryCount).toBe(0);

    expect(report.afterViewAllSearch).not.toContain("digest=1");
    expect(report.afterViewAllCards).toBe(8);
    expect(report.afterViewAllHasLoadMore).toBe(true);
    expect(report.afterViewAllFirstRunId).toBe("run-view-all-1");
    expect(report.afterViewAllCall).toBe(
      "/api/recommendations?status=recommended&limit=24&offset=0",
    );

    expect(report.undoneRomanceInFilteredDecisions).toBe(false);
    expect(report.filteredDecisionCountAfterUndo).toBe(24);
    expect(report.decisionsLoadMoreUrl).toBe(
      "/api/recommendations?status=decisions&limit=24&offset=24&genre=Science+Fiction",
    );

    expect(report.updatingNoticeShownDuringRefresh).toBe(true);
    expect(report.cardsDuringRefresh).toEqual([601]);
    expect(report.cardsAfterRefreshError).toEqual([601]);
    expect(report.errorAlertVisible).toBe(true);
    expect(report.everFlashedRomanceCard).toBe(false);
    expect(report.cardsAfterRetrySuccess).toEqual([601, 603]);
  }, 60_000);
});
