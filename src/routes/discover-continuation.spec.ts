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
          export async function goto(url) {
            const resolved = new URL(url, window.location.href);
            window.history.replaceState({}, '', resolved);
            setHarnessUrl(resolved.href);
          }
          export function pushState(url) {
            const resolved = new URL(url, window.location.href);
            window.history.replaceState({}, '', resolved);
            setHarnessUrl(resolved.href);
          }
          export async function invalidateAll() {}
        `;
      }
      if (id === virtualFormsId) {
        return `
          export function enhance() {
            return { destroy() {} };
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
            score: 96 - id * 0.1,
            metadata_confidence: 0.9,
            status,
            source_name: 'Feed',
            recommendation_run_id: status === 'recommended' ? runId : '',
          });

          const recommendationCalls = [];
          const telemetryCalls = [];
          let callIndex = 0;

          window.__getCapturedCalls = () => ({
            recommendationCalls: [...recommendationCalls],
            telemetryCalls: [...telemetryCalls],
          });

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
              const parsed = new URL(url, 'http://bookward.test');
              const search = parsed.searchParams.get('search') || '';
              if (search === 'Dune') {
                const offset = Number(parsed.searchParams.get('offset') || '0');
                if (offset === 0) {
                  const items = Array.from({ length: 8 }, (_, idx) =>
                    makeBook(400 + idx + 1, 'Dune Match ' + (idx + 1), 'recommended', 'run-filtered-seed-1'),
                  );
                  return new Response(
                    JSON.stringify({
                      items,
                      has_more: true,
                      recommendation_run_id: 'run-filtered-seed-1',
                    }),
                    {
                      status: 200,
                      headers: {
                        'content-type': 'application/json',
                        'x-bookward-has-more': 'true',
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

          // Initial SSR payload: 8 recommended books + 1 saved book, recommendation_run_id = 'run-ssr-seed-001'
          const ssrBooks = [
            ...Array.from({ length: 8 }, (_, idx) =>
              makeBook(100 + idx + 1, 'SSR Discover ' + (idx + 1), 'recommended', 'run-ssr-seed-001'),
            ),
            makeBook(199, 'SSR Shortlisted', 'saved', ''),
          ];

          const state = $state({
            data: {
              user: { id: 1, username: 'reader', role: 'member', profile_id: 'default', must_change_password: false },
              recommendation_run_id: 'run-ssr-seed-001',
              books: ssrBooks,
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

          window.__mountContinuationApp = () => {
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
});
