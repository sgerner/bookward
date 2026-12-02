import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { svelte } from "@sveltejs/vite-plugin-svelte";
import { build, type Plugin, type Rollup } from "vite";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "#lib/components/svelte-dom-test-harness.js";

const { mockPage } = vi.hoisted(() => ({
  mockPage: {
    url: new URL("http://bookward.test/"),
    shallow: null as { url: URL } | null,
  },
}));

vi.mock("$app/state", () => ({
  page: mockPage,
}));

vi.mock("$app/navigation", () => ({
  goto: vi.fn(),
  refreshAll: vi.fn(),
}));

vi.mock("$app/forms", () => ({
  enhance: vi.fn(),
}));

import Page from "./+page.svelte";
import { load } from "./+page.js";
import SourcesView from "#lib/components/reader/SourcesView.svelte";
import SettingsView from "#lib/components/reader/SettingsView.svelte";

const createServerData = () => ({
  user: {
    user_id: "user-1",
    profile_id: "profile-ssr-42",
    username: "reader",
    display_name: "Reader",
    role: "admin",
  },
  recommendation_run_id: "run-1",
  books: [],
  recommendations_has_more: false,
  recommendation_genres: [],
  decisions: [],
  decisions_has_more: false,
  decision_genres: [],
  history: [],
  readCount: 4,
  backupStatus: {
    enabled: false,
    interval_hours: 24,
    retention_count: 14,
    last_success_at: null,
    last_error: null,
    next_backup_at: null,
    backups: [],
  },
  digestReview: { requested: false, ids: [], books: [] },
  sources: [
    {
      id: 7,
      label: "Speculative Review",
      url: "https://example.org/feed.xml",
      kind: "web",
      lifecycle: "permanent",
      enabled: 1,
      is_custom: 1,
      last_scanned_at: "2026-06-01T10:00:00Z",
      last_status: "ok",
      filters: { include_genres: [], exclude_genres: [] },
    },
  ],
  profile: {
    goodreads_url: "",
    goodreads_rss_last_sync_at: "",
    goodreads_rss_last_status: "",
    goodreads_rss_last_attempt_at: "",
    goodreads_rss_last_error: "",
    default_source_enabled: 1,
    librar_url: "",
    librar_connected: 0,
    embedding_backend: "local",
    embedding_model: "local-hash-v1",
    embedding_url: "",
    embedding_api_key_set: false,
    nyt_api_key_set: false,
    librarr_url: "",
    librarr_api_key_set: false,
    librarr_media_type: "audiobook",
    source_sync_interval_hours: 24,
    digest: {
      enabled: false,
      channels: [] as Array<"discord" | "email">,
      day: 5,
      time: "14:00",
      timezone: "UTC",
      minimum_score: 60,
      maximum_books: 5,
      only_new: true,
      app_url: "",
      discord_webhook_set: false,
      email_to: "",
      email_from: "",
      smtp_host: "",
      smtp_port: 587,
      smtp_security: "starttls",
      smtp_username_set: false,
      smtp_password_set: false,
      last_period: "",
      last_delivery: null,
    },
    associations: {
      openlibrary_enabled: false,
      openlibrary_contact: "",
      librarything_enabled: false,
      librarything_api_key_set: false,
      google_books_api_key_set: false,
    },
    llm_rerank: {
      enabled: false,
      provider: "",
      api_url: "",
      api_key_set: false,
      model: "",
    },
    api_tokens: [],
  },
});

async function runLoad(
  path: string,
  overrides: Record<string, unknown> = {},
) {
  const result = await load({
    url: new URL(path),
    data: { ...createServerData(), ...overrides },
  } as never);
  if (!result) throw new Error("Expected PageLoad to return data");
  return result as {
    initialSourcesView: unknown;
    initialSettingsView: unknown;
    [key: string]: unknown;
  };
}

describe("universal +page.ts view preloading and SSR form rendering", () => {
  it("returns null view components on /, ?view=saved, and ?view=decisions", async () => {
    for (const path of [
      "http://bookward.test/",
      "http://bookward.test/?view=saved",
      "http://bookward.test/?view=decisions",
      "http://bookward.test/?view=decisions&filter=read",
    ]) {
      const resolved = await runLoad(path);
      expect(resolved.initialSourcesView).toBeNull();
      expect(resolved.initialSettingsView).toBeNull();
    }
  });

  it("preloads SourcesView on ?view=sources and SSR-renders full forms with __profile_id", async () => {
    const url = new URL("http://bookward.test/?view=sources");
    mockPage.url = url;
    mockPage.shallow = null;

    const resolved = await runLoad(url.href);
    expect(resolved.initialSourcesView).toBe(SourcesView);
    expect(resolved.initialSettingsView).toBeNull();

    const { body } = render(Page, {
      props: {
        data: resolved as never,
        form: null,
      },
    });
    expect(body).toContain("Choose your sources.");
    expect(body).toContain("Speculative Review");
    expect(body).toContain('action="?/source"');
    expect(body).toContain('action="?/configureSourceSchedule"');
    expect(body).toContain('name="__profile_id" value="profile-ssr-42"');

    const { body: zeroMatchBody } = render(Page, {
      props: {
        data: resolved as never,
        form: {
          error: true,
          message: "0 of 6 books in this feed matched these filters.",
          editSource: {
            id: 7,
            label: "Speculative Review Edited",
            url: "https://example.org/new-feed.xml",
          },
          editZeroMatchConfirm: {
            id: 7,
            rawCount: 6,
          },
          sourceZeroMatchConfirm: {
            label: "Cyberpunk Feed",
            url: "https://cyberpunk.example/rss.xml",
            lifecycle: "one_time",
            includeGenres: "cyberpunk",
            excludeGenres: "romance",
            rawCount: 8,
          },
        } as never,
      },
    });
    expect(zeroMatchBody).toContain("Confirm &amp; save zero-match source");
    expect(zeroMatchBody).toContain("0 of 6 books in this feed matched the active genre filters.");
    expect(zeroMatchBody).toContain("Confirm &amp; add zero-match source");
    expect(zeroMatchBody).toContain('value="Cyberpunk Feed"');
    expect(zeroMatchBody).toContain('value="https://cyberpunk.example/rss.xml"');
    expect(zeroMatchBody).toContain('value="cyberpunk"');
    expect(zeroMatchBody).toContain('value="romance"');
  });

  it("preloads SettingsView on ?view=settings and SSR-renders full Settings cards with __profile_id", async () => {
    const url = new URL("http://bookward.test/?view=settings");
    mockPage.url = url;
    mockPage.shallow = null;

    const resolved = await runLoad(url.href);
    expect(resolved.initialSettingsView).toBe(SettingsView);
    expect(resolved.initialSourcesView).toBeNull();

    const { body } = render(Page, {
      props: {
        data: resolved as never,
        form: null,
      },
    });
    expect(body).toContain(">Settings.</h1>");
    expect(body).toContain("Backup &amp; recovery");
    expect(body).toContain('id="librarr-settings"');
    expect(body).toContain('action="?/configureDigest"');
    expect(body).toContain('action="?/createApiToken"');
    expect(body).toContain('name="__profile_id" value="profile-ssr-42"');
  });

  it("preloads SettingsView when restoreFenced is active even on / or ?view=sources", async () => {
    for (const path of [
      "http://bookward.test/",
      "http://bookward.test/?view=sources",
    ]) {
      const resolved = await runLoad(path, {
        restoreFenced: true,
        restoreFenceDetail: "Interrupted restore requires recovery.",
      });
      expect(resolved.initialSettingsView).toBe(SettingsView);
      expect(resolved.initialSourcesView).toBeNull();
    }
  });

  it("excludes inactive views, modals, and their helpers from the initial / static JS closure", async () => {
    const rootDir = process.cwd();
    const sveltekitShims: Record<string, string> = {
      "$app/state":
        "export const page = { url: new URL('http://bookward.test/'), shallow: null };",
      "$app/navigation":
        "export async function refreshAll() {} export async function goto() {}",
      "$app/forms":
        "export function enhance() { return { destroy() {} }; } export async function applyAction() {} export function deserialize(t) { return JSON.parse(t); }",
    };

    const shimPlugin: Plugin = {
      name: "bookward-static-closure-shims",
      enforce: "pre",
      resolveId(source) {
        if (source in sveltekitShims) return `\0closure-shim:${source}`;
        if (source.endsWith(".svg")) return "\0closure-shim:svg";
        if (source.endsWith(".css") || source.includes(".css?")) {
          return "\0closure-shim:css";
        }
        return null;
      },
      load(id) {
        if (id.startsWith("\0closure-shim:$app/")) {
          return sveltekitShims[id.slice("\0closure-shim:".length)];
        }
        if (id === "\0closure-shim:svg") return "export default '/mock.svg';";
        if (id === "\0closure-shim:css") return "export default '';";
        return null;
      },
    };

    const buildResult = await build({
      root: rootDir,
      configFile: false,
      logLevel: "silent",
      plugins: [
        shimPlugin,
        ...(svelte({
          compilerOptions: {
            dev: false,
            runes: ({ filename }) =>
              filename.split(/[/\\]/).includes("node_modules") ? undefined : true,
          },
        }) as Plugin[]),
      ],
      resolve: {
        conditions: ["browser", "import", "module", "default"],
      },
      build: {
        write: false,
        minify: false,
        target: "esnext",
        rollupOptions: {
          preserveEntrySignatures: "strict",
          input: {
            layout: join(rootDir, "src/routes/+layout.svelte"),
            pageLoad: join(rootDir, "src/routes/+page.ts"),
            page: join(rootDir, "src/routes/+page.svelte"),
          },
          output: {
            format: "es",
          },
        },
      },
    });

    const outputs = Array.isArray(buildResult) ? buildResult : [buildResult];
    const chunksByFile = new Map<string, Rollup.OutputChunk>();
    for (const out of outputs) {
      if (!("output" in out)) continue;
      for (const item of (out as Rollup.RollupOutput).output) {
        if (item.type === "chunk") {
          chunksByFile.set(item.fileName, item);
        }
      }
    }

    const entryChunks = [...chunksByFile.values()].filter((chunk) => chunk.isEntry);
    expect(entryChunks.map((chunk) => chunk.name).sort()).toEqual([
      "layout",
      "page",
      "pageLoad",
    ]);

    const staticChunkNames = new Set<string>();
    const walkStaticChunks = (fileName: string) => {
      if (staticChunkNames.has(fileName)) return;
      const chunk = chunksByFile.get(fileName);
      if (!chunk) return;
      staticChunkNames.add(fileName);
      for (const imported of chunk.imports) {
        walkStaticChunks(imported);
      }
    };
    for (const entry of entryChunks) {
      walkStaticChunks(entry.fileName);
    }

    const staticModuleIds = [...staticChunkNames].flatMap(
      (fileName) => chunksByFile.get(fileName)?.moduleIds ?? [],
    );
    const dynamicModuleIds = [...chunksByFile.values()]
      .filter((chunk) => !staticChunkNames.has(chunk.fileName))
      .flatMap((chunk) => chunk.moduleIds);

    const lazySurfacePaths = [
      "src/lib/components/reader/SourcesView.svelte",
      "src/lib/components/reader/SettingsView.svelte",
      "src/lib/components/reader/ReadingHistoryPanel.svelte",
      "src/lib/components/reader/MarkReadModal.svelte",
      "src/lib/components/reader/LibrarrModal.svelte",
    ];
    for (const surface of lazySurfacePaths) {
      expect(
        dynamicModuleIds.some((id) => id.endsWith(surface)),
        `${surface} should be emitted in a dynamically imported chunk`,
      ).toBe(true);
      expect(
        staticModuleIds.some((id) => id.endsWith(surface)),
        `${surface} must not be included in the initial / static closure`,
      ).toBe(false);
    }

    const lazyHelperPaths = [
      "src/lib/components/ModalDialog.svelte",
      "src/lib/librarr-stream.ts",
      "src/lib/api-token-clipboard.ts",
      "src/lib/digest-ui.ts",
      "src/lib/source-health.ts",
      "src/lib/models-catalog.ts",
    ];
    for (const helper of lazyHelperPaths) {
      expect(
        staticModuleIds.some((id) => id.endsWith(helper)),
        `${helper} must not be included in the initial / static closure`,
      ).toBe(false);
    }

    expect(
      staticModuleIds.some((id) => id.endsWith("src/routes/+page.svelte")),
    ).toBe(true);
    const combinedInMemoryStaticJs = [...staticChunkNames]
      .map((fileName) => chunksByFile.get(fileName)?.code ?? "")
      .join("\n");
    expect(combinedInMemoryStaticJs).toContain("Browse recommendations");
    expect(combinedInMemoryStaticJs).not.toContain("Choose your sources.");
    expect(combinedInMemoryStaticJs).not.toContain("Backup & recovery");
    expect(combinedInMemoryStaticJs).not.toContain("mark-read-title");
    expect(combinedInMemoryStaticJs).not.toContain("librarr-search-title");
    expect(combinedInMemoryStaticJs).not.toContain("/api/reading-history/scores");
    expect(combinedInMemoryStaticJs).not.toContain("Could not load models.dev catalog.");

    const clientDir = join(rootDir, ".svelte-kit/output/client");
    const manifestPath = join(clientDir, ".vite/manifest.json");
    if (!existsSync(manifestPath)) return;

    const manifest = JSON.parse(readFileSync(manifestPath, "utf8")) as Record<
      string,
      {
        file: string;
        isEntry?: boolean;
        imports?: string[];
        dynamicImports?: string[];
      }
    >;

    const node2Key = Object.keys(manifest).find((key) => key.includes("nodes/2"));
    expect(node2Key).toBeDefined();
    const node2 = manifest[node2Key!];
    expect(node2.dynamicImports ?? []).toEqual(
      expect.arrayContaining(lazySurfacePaths),
    );

    const staticKeys = new Set<string>();
    const staticFiles = new Set<string>();
    const walkStatic = (key: string) => {
      if (staticKeys.has(key) || !(key in manifest)) return;
      staticKeys.add(key);
      const entry = manifest[key];
      if (entry.file?.endsWith(".js")) staticFiles.add(entry.file);
      for (const imported of entry.imports ?? []) walkStatic(imported);
    };

    for (const key of Object.keys(manifest)) {
      if (
        manifest[key].isEntry ||
        key.includes("nodes/0") ||
        key.includes("nodes/2")
      ) {
        walkStatic(key);
      }
    }

    const combinedStaticJs = [...staticFiles]
      .map((rel) => readFileSync(join(clientDir, rel), "utf8"))
      .join("\n");

    expect(combinedStaticJs).not.toContain("Choose your sources.");
    expect(combinedStaticJs).not.toContain("Backup & recovery");
    expect(combinedStaticJs).not.toContain("mark-read-title");
    expect(combinedStaticJs).not.toContain("librarr-search-title");
    expect(combinedStaticJs).not.toContain("/api/reading-history/scores");
    expect(combinedStaticJs).not.toContain("Could not load models.dev catalog.");
  });
});

describe("lazy view/modal client interactions and focus restoration", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const pageSource = readFileSync(new URL("./+page.svelte", import.meta.url), "utf8");
    const lazyPageSource = pageSource
      .replace(
        '<script lang="ts">',
        `<script lang="ts">
          function testLazyImport<T>(key: string, load: () => Promise<T>): Promise<T> {
            const testWindow = window as unknown as { __failLazyImport?: string };
            if (testWindow.__failLazyImport === key) {
              testWindow.__failLazyImport = "";
              return Promise.reject<T>(new Error("Simulated lazy import failure"));
            }
            return load();
          }
        `,
      )
      .replace(
        /import\(\s*("#lib\/components\/reader\/ReadingHistoryPanel\.svelte")\s*\)/,
        'testLazyImport("history", () => import($1))',
      )
      .replace(
        /import\(\s*("#lib\/components\/reader\/LibrarrModal\.svelte")\s*\)/,
        'testLazyImport("librarr", () => import($1))',
      );
    expect(lazyPageSource).toContain('testLazyImport("history"');
    expect(lazyPageSource).toContain('testLazyImport("librarr"');
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_lazy_entry.ts",
      files: {
        "src/routes/+page.svelte": lazyPageSource,
        "src/routes/__virtual_LazyHost.svelte": `
          <script lang="ts">
            import ReaderPage from './+page.svelte';

            let profileId = $state('profile-a');
            let librarrConnected = $state(0);

            const savedBook = {
              id: 501,
              title: 'The Dispossessed',
              author: 'Ursula K. Le Guin',
              synopsis: 'Two twin worlds.',
              cover_url: '',
              source_url: '',
              published_on: '1974-05-01',
              published_kind: 'published',
              genres: ['Science Fiction'],
              score: 94,
              metadata_confidence: 0.95,
              reason: 'Matches speculative classics.',
              status: 'saved',
              source: 'Bookward Curated',
              recommendation_run_id: 'run-lazy',
            };

            const data = $derived({
              user: {
                id: 1,
                username: 'reader',
                display_name: 'Reader',
                role: 'admin',
                profile_id: profileId,
                must_change_password: false,
                auth_methods: ['password'],
              },
              recommendation_run_id: 'run-lazy',
              books: [savedBook],
              recommendations_has_more: false,
              recommendation_genres: ['Science Fiction'],
              decisions: [],
              decisions_has_more: false,
              decision_genres: [],
              history: [],
              readCount: 1,
              backupStatus: {
                enabled: false,
                interval_hours: 24,
                retention_count: 7,
                last_success_at: null,
                last_error: null,
                next_backup_at: null,
                backups: [],
              },
              digestReview: { requested: false, ids: [], books: [] },
              sources: [],
              profile: {
                goodreads_url: '',
                goodreads_rss_last_sync_at: '',
                goodreads_rss_last_status: '',
                goodreads_rss_last_attempt_at: '',
                goodreads_rss_last_error: '',
                default_source_enabled: 1,
                librar_url: librarrConnected ? 'http://librarr.local' : '',
                librar_connected: librarrConnected,
                embedding_backend: 'local',
                embedding_model: 'local-hash-v1',
                embedding_url: '',
                embedding_api_key_set: false,
                librarr_url: librarrConnected ? 'http://librarr.local' : '',
                librarr_api_key_set: Boolean(librarrConnected),
                librarr_media_type: 'ebook',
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
              initialSourcesView: null,
              initialSettingsView: null,
            });

            export function connectLibrarr() {
              librarrConnected = 1;
            }

            export function switchProfile(nextId: string) {
              profileId = nextId;
            }
          </script>

          <ReaderPage {data} form={null} />
        `,
        "src/routes/__virtual_lazy_entry.ts": `
          import { flushSync, mount } from 'svelte';
          import LazyHost from './__virtual_LazyHost.svelte';

          (window as unknown as { __historyFetches: string[] }).__historyFetches = [];
          (window as unknown as { __scoreQueries: string[] }).__scoreQueries = [];
          (window as unknown as { __lazyUnhandledRejections: string[] }).__lazyUnhandledRejections = [];
          window.addEventListener('unhandledrejection', (event) => {
            (window as unknown as { __lazyUnhandledRejections: string[] }).__lazyUnhandledRejections.push(String(event.reason));
            event.preventDefault();
          });
          window.fetch = async (input, init) => {
            const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
            const parsed = new URL(rawUrl, 'http://bookward.test');
            if (parsed.pathname === '/api/reading-history') {
              const headers = new Headers(init?.headers);
              (window as unknown as { __historyFetches: string[] }).__historyFetches.push(
                headers.get('x-bookward-profile') ?? 'none',
              );
              return new Response(
                JSON.stringify({
                  items: [
                    {
                      id: 11,
                      title: 'Dune',
                      author: 'Frank Herbert',
                      rating: 5,
                      read_at: '2026-01-15',
                      source: 'manual',
                      created_at: '2026-01-15T00:00:00Z',
                      rank_score: 90,
                      algorithm_score: 90,
                      algorithm_explanation: ['Classic sci-fi'],
                      metadata_confidence: 0.95,
                    },
                    {
                      id: 12,
                      title: 'Left Hand of Darkness',
                      author: 'Ursula K. Le Guin',
                      rating: null,
                      read_at: '2026-01-10',
                      source: 'manual',
                      created_at: '2026-01-10T00:00:00Z',
                      rank_score: null,
                      algorithm_score: null,
                      algorithm_explanation: [],
                      metadata_confidence: null,
                    },
                  ],
                }),
                { status: 200, headers: { 'content-type': 'application/json' } },
              );
            }
            if (parsed.pathname === '/api/reading-history/scores') {
              const headers = new Headers(init?.headers);
              (window as unknown as { __scoreQueries: string[] }).__scoreQueries.push(
                (headers.get('x-bookward-profile') ?? 'none') + ':' + parsed.search,
              );
              return new Response(
                JSON.stringify({
                  scores: [
                    {
                      id: 12,
                      algorithm_score: null,
                      algorithm_explanation: [],
                      metadata_confidence: 0.8,
                    },
                  ],
                }),
                {
                  status: 200,
                  headers: { 'content-type': 'application/json' },
                },
              );
            }
            if (parsed.pathname === '/api/librarr/search') {
              return new Response(JSON.stringify({ results: [] }), {
                status: 200,
                headers: { 'content-type': 'application/json' },
              });
            }
            if (parsed.pathname === '/api/librarr/search/stream') {
              return new Response('Not found', { status: 404 });
            }
            return new Response(JSON.stringify({ ok: true }), {
              status: 200,
              headers: { 'content-type': 'application/json' },
            });
          };

          const host = mount(LazyHost, { target: document.getElementById('app')! });
          (window as unknown as { __host: typeof host; __flush: typeof flushSync }).__host = host;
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

  it("awaits SettingsView in goToLibrarrSettings, restores async LibrarrModal opener focus, and invalidates reading-history cache on profile switch", async () => {
    // 1. Navigate to Shortlist and click "Set up Librarr" -> awaits SettingsView and focuses #librarr-settings input
    const librarrSetupFocus = await session.evaluate<{
      hasLibrarrForm: boolean;
      focusedId: string | null;
    }>(`(async () => {
      const shortlistBtn = Array.from(document.querySelectorAll('header nav button')).find(
        (b) => b.textContent?.includes('Shortlist'),
      );
      shortlistBtn.click();
      window.__flush();

      const setupBtn = Array.from(document.querySelectorAll('button')).find(
        (b) => b.textContent?.includes('Set up Librarr'),
      );
      setupBtn.click();
      for (let i = 0; i < 30 && !document.getElementById('librarr-settings'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 20));
      return {
        hasLibrarrForm: Boolean(document.getElementById('librarr-settings')),
        focusedId: document.activeElement?.id ?? null,
      };
    })()`);
    expect(librarrSetupFocus).toEqual({
      hasLibrarrForm: true,
      focusedId: "librarr-settings",
    });

    // 2. Enable Librarr, open LibrarrModal from Shortlist, close it, and verify focus returns to exact opener button
    const librarrModalFocus = await session.evaluate<{
      loadErrorVisible: boolean;
      retryText: string | null;
      failureFocusRestored: boolean;
      openedModal: boolean;
      restoredAriaLabel: string | null;
      unhandledLazyRejections: string[];
    }>(`(async () => {
      window.__host.connectLibrarr();
      window.__flush();

      const shortlistBtn = Array.from(document.querySelectorAll('header nav button')).find(
        (b) => b.textContent?.includes('Shortlist'),
      );
      shortlistBtn.click();
      window.__flush();

      const findBtn = document.querySelector('button[aria-label^="Find in Librarr:"]');
      findBtn.focus();
      window.__failLazyImport = 'librarr';
      findBtn.click();
      for (let i = 0; i < 30 && !document.querySelector('button[aria-label="Retry Librarr search"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const retryButton = document.querySelector('button[aria-label="Retry Librarr search"]');
      const loadErrorVisible = Boolean(retryButton && retryButton.closest('[role="alert"]'));
      const retryText = retryButton?.textContent?.trim() ?? null;
      const failureFocusRestored = document.activeElement === findBtn;
      retryButton?.click();
      for (let i = 0; i < 30 && !document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
      const openedModal = Boolean(dialog && dialog.matches(':modal'));
      dialog.querySelector('button[aria-label="Close Librarr search"]').click();
      for (let i = 0; i < 20 && document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      return {
        loadErrorVisible,
        retryText,
        failureFocusRestored,
        openedModal,
        restoredAriaLabel: document.activeElement?.getAttribute('aria-label') ?? null,
        unhandledLazyRejections: window.__lazyUnhandledRejections,
      };
    })()`);
    expect(librarrModalFocus).toEqual({
      loadErrorVisible: true,
      retryText: "Try again",
      failureFocusRestored: true,
      openedModal: true,
      restoredAriaLabel: "Find in Librarr: The Dispossessed by Ursula K. Le Guin",
      unhandledLazyRejections: [],
    });

    // 3. Open Reading History (fetches once for profile-a + ?ids=12 only), switch away & back (cached, no re-fetch), then switch profile-b (re-fetches!)
    const historyTelemetry = await session.evaluate<{
      historyLoadErrorVisible: boolean;
      historyFetchesBeforeRetry: number;
      historyFetches: string[];
      scoreQueries: string[];
      unhandledLazyRejections: string[];
    }>(`(async () => {
      const clickNav = (label) => {
        const btn = Array.from(document.querySelectorAll('header nav button')).find(
          (b) => b.textContent?.includes(label),
        );
        btn.click();
        window.__flush();
      };

      clickNav('History');
      const readChip = Array.from(document.querySelectorAll('section[aria-label="History filters"] button')).find(
        (b) => b.textContent?.includes('Read'),
      );
      window.__failLazyImport = 'history';
      readChip.click();
      for (let i = 0; i < 30 && !document.querySelector('button[aria-label="Retry loading read books"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const historyRetry = document.querySelector('button[aria-label="Retry loading read books"]');
      const historyLoadErrorVisible = Boolean(
        historyRetry && historyRetry.closest('section[aria-label="Read books"]')?.querySelector('[role="alert"]'),
      );
      const historyFetchesBeforeRetry = window.__historyFetches.length;
      historyRetry?.click();
      for (let i = 0; i < 30 && (!document.querySelector('section[aria-label="Read books"] article') || window.__scoreQueries.length < 1); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      // Navigate away and back to History -> Read: cache should prevent duplicate fetch & duplicate ?ids=12 score fetch for profile-a
      clickNav('Shortlist');
      clickNav('History');
      const readChipAgain = Array.from(document.querySelectorAll('section[aria-label="History filters"] button')).find(
        (b) => b.textContent?.includes('Read'),
      );
      readChipAgain.click();
      window.__flush();
      await new Promise((r) => setTimeout(r, 30));

      // Switch profile -> cacheKey resets -> triggers fresh fetch + fresh ?ids=12 score fetch for profile-b
      window.__host.switchProfile('profile-b');
      window.__flush();
      for (let i = 0; i < 30 && (window.__historyFetches.length < 2 || window.__scoreQueries.length < 2); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      return {
        historyLoadErrorVisible,
        historyFetchesBeforeRetry,
        historyFetches: window.__historyFetches,
        scoreQueries: window.__scoreQueries,
        unhandledLazyRejections: window.__lazyUnhandledRejections,
      };
    })()`);
    expect(historyTelemetry.historyLoadErrorVisible).toBe(true);
    expect(historyTelemetry.historyFetchesBeforeRetry).toBe(0);
    expect(historyTelemetry).toEqual({
      historyLoadErrorVisible: true,
      historyFetchesBeforeRetry: 0,
      historyFetches: ["profile-a", "profile-b"],
      scoreQueries: ["profile-a:?ids=12", "profile-b:?ids=12"],
      unhandledLazyRejections: [],
    });
  });
});
