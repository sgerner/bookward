import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { build, type Plugin, type Rolldown } from "vite";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { render } from "svelte/server";
import {
  CdpBrowserSession,
  OPEN_BOOK_DETAILS,
  compileSvelteClientBundle,
  createTestBuildPlugins,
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
    expect(body).toContain("sources-panel-tab-import");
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
        } as never,
      },
    });
    expect(zeroMatchBody).toContain("Confirm &amp; save");
    expect(zeroMatchBody).toContain("0 of 6 matched active filters.");

    const { body: addZeroMatchBody } = render(Page, {
      props: {
        data: resolved as never,
        form: {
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
    expect(addZeroMatchBody).toContain("Confirm &amp; add anyway");
    expect(addZeroMatchBody).toContain('value="Cyberpunk Feed"');
    expect(addZeroMatchBody).toContain('value="https://cyberpunk.example/rss.xml"');
    expect(addZeroMatchBody).toContain('value="cyberpunk"');
    expect(addZeroMatchBody).toContain('value="romance"');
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
    expect(body).toContain('action="?/configureLlmRerank"');
    expect(body).toContain("Ollama · local native");
    expect(body).toContain('action="?/configureDigest"');
    expect(body).toContain('action="?/createApiToken"');
    expect(body).toContain('name="__profile_id" value="profile-ssr-42"');
  });

  it("shows the Goodreads RSS warning recorded by a succeeded sync", async () => {
    const url = new URL("http://bookward.test/?view=settings");
    mockPage.url = url;
    mockPage.shallow = null;

    const resolved = await runLoad(url.href);
    const { body } = render(Page, {
      props: {
        data: {
          ...resolved,
          profile: {
            ...(resolved.profile as object),
            goodreads_rss_last_status: "succeeded",
            goodreads_rss_last_error: "Goodreads retired shelf RSS feeds.",
          },
        } as never,
        form: null,
      },
    });
    expect(body).toContain("Goodreads retired shelf RSS feeds.");
    expect(body).not.toContain("Goodreads RSS sync failed");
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
        "export function enhance(form) { return typeof form === 'object' ? { destroy() {} } : () => {}; } export async function applyAction() {} export function deserialize(t) { return JSON.parse(t); }",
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
        ...createTestBuildPlugins({ rootDir }),
      ],
      resolve: {
        conditions: ["browser", "import", "module", "default"],
      },
      build: {
        write: false,
        minify: false,
        target: "esnext",
        rolldownOptions: {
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
    const chunksByFile = new Map<string, Rolldown.OutputChunk>();
    for (const out of outputs) {
      if (!("output" in out)) continue;
      for (const item of out.output) {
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
      "src/lib/components/reader/RemoveReadModal.svelte",
      "src/lib/librarr-stream.ts",
      "src/lib/librarr-waitlist-form-action.ts",
      "src/lib/mark-read-form-action.ts",
      "src/lib/source-edit-form-action.ts",
      "src/lib/submitter-focus.ts",
      "src/lib/reading-history-delete.ts",
      "src/lib/api-token-clipboard.ts",
      "src/lib/digest-ui.ts",
      "src/lib/llm-rerank.ts",
      "src/lib/llm-rerank-ui.ts",
      "src/lib/source-health.ts",
      "src/lib/models-catalog.ts",
    ];
    const hasRemoveReadModalFile = existsSync(
      join(rootDir, "src/lib/components/reader/RemoveReadModal.svelte"),
    );
    if (hasRemoveReadModalFile) {
      expect(
        dynamicModuleIds.some((id) =>
          id.endsWith("src/lib/components/reader/RemoveReadModal.svelte"),
        ),
        "src/lib/components/reader/RemoveReadModal.svelte should be emitted in a dynamically imported chunk",
      ).toBe(true);
    }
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
    expect(combinedInMemoryStaticJs).not.toContain("createMarkReadSubmit");
    expect(combinedInMemoryStaticJs).not.toContain("createLibrarrWaitlistSubmit");
    expect(combinedInMemoryStaticJs).not.toContain("createSourceEditSubmit");
    expect(combinedInMemoryStaticJs).not.toContain("preserveFocusAfterReadDeletion");
    expect(combinedInMemoryStaticJs).not.toContain("remove-read-dialog");
    expect(combinedInMemoryStaticJs).not.toContain("/api/reading-history/scores");
    expect(combinedInMemoryStaticJs).not.toContain("Could not load models.dev catalog.");

    const clientDir = join(rootDir, ".svelte-kit/output/client");
    const manifestPath = join(clientDir, ".vite/manifest.json");
    const requireClientManifest =
      process.env.BOOKWARD_REQUIRE_CLIENT_MANIFEST?.trim();
    const hasClientManifest = existsSync(manifestPath);
    if (!requireClientManifest) {
      if (!hasClientManifest) return;
    } else {
      expect(
        requireClientManifest,
        'BOOKWARD_REQUIRE_CLIENT_MANIFEST must be unset or "1"',
      ).toBe("1");
      expect(
        hasClientManifest,
        "Expected .svelte-kit/output/client/.vite/manifest.json to exist when BOOKWARD_REQUIRE_CLIENT_MANIFEST=1 (run npm run build before npm test)",
      ).toBe(true);
    }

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

    if (hasRemoveReadModalFile) {
      const settingsViewKey = Object.keys(manifest).find((key) =>
        key.endsWith("src/lib/components/reader/SettingsView.svelte"),
      );
      expect(settingsViewKey).toBeDefined();
      expect(manifest[settingsViewKey!].dynamicImports ?? []).toContain(
        "src/lib/components/reader/RemoveReadModal.svelte",
      );
      const settingsStaticKeys = new Set<string>();
      const walkSettingsStatic = (key: string) => {
        if (settingsStaticKeys.has(key) || !(key in manifest)) return;
        settingsStaticKeys.add(key);
        for (const imported of manifest[key].imports ?? []) walkSettingsStatic(imported);
      };
      walkSettingsStatic(settingsViewKey!);
      expect(
        [...settingsStaticKeys].some((key) =>
          key.endsWith("src/lib/components/reader/RemoveReadModal.svelte"),
        ),
        "RemoveReadModal.svelte must not be in SettingsView.svelte static closure",
      ).toBe(false);
    }

    const combinedStaticJs = [...staticFiles]
      .map((rel) => readFileSync(join(clientDir, rel), "utf8"))
      .join("\n");

    expect(combinedStaticJs).not.toContain("Choose your sources.");
    expect(combinedStaticJs).not.toContain("Backup & recovery");
    expect(combinedStaticJs).not.toContain("mark-read-title");
    expect(combinedStaticJs).not.toContain("librarr-search-title");
    expect(combinedStaticJs).not.toContain("Librarr could not waitlist that book.");
    expect(combinedStaticJs).not.toContain("Where should this book go?");
    expect(combinedStaticJs).not.toContain("remove-read-dialog");
    expect(combinedStaticJs).not.toContain("Could not remove this book from read history.");
    expect(combinedStaticJs).not.toContain("Another read edition of this book is still in your history");
    expect(combinedStaticJs).not.toContain("/api/reading-history/scores");
    expect(combinedStaticJs).not.toContain("Could not load models.dev catalog.");
  });
});

describe("lazy view/modal client interactions and focus restoration", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_lazy_entry.ts",
      files: {
        "src/routes/__virtual_LazyHost.svelte": `
          <script lang="ts">
            import ReaderPage from './+page.svelte';

            let profileId = $state('profile-a');
            let librarrConnected = $state(0);
            let goodreadsUrl = $state('');
            let readCount = $state(1);
            let recentHistory = $state<Array<Record<string, unknown>>>([]);
            let extraBooks = $state<Array<Record<string, unknown>>>([]);
            let catalogAuditJobId = $state<string | null>(null);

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
              books: [savedBook, ...extraBooks],
              recommendations_has_more: false,
              recommendation_genres: ['Science Fiction'],
              decisions: [],
              decisions_has_more: false,
              decision_genres: [],
              history: recentHistory,
              readCount,
              catalogQuality: {
                statuses: [{ quality_status: 'verified', count: 8 }],
                identifiers: {
                  total: 10,
                  with_isbn13: 8,
                  with_catalog_match: 8,
                },
                flags: {},
                version: 'v1',
                audit: {
                  status: catalogAuditJobId ? 'running' : 'idle',
                  active: Boolean(catalogAuditJobId),
                  mode: 'incremental',
                  last_mode: null,
                  batch_size: 50,
                  subbatch_size: 10,
                  remaining: catalogAuditJobId ? 2 : 0,
                  progress: catalogAuditJobId ? 0.25 : 0,
                  started_at: catalogAuditJobId ? '2026-12-02T12:00:00Z' : null,
                  completed_at: null,
                  job_id: catalogAuditJobId,
                  last_error: null,
                  can_retry: false,
                },
              },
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
              sources: [
                {
                  id: 7,
                  name: 'Reactor Magazine',
                  label: 'Reactor Magazine',
                  url: 'https://reactormag.com/feed',
                  enabled: 1,
                  kind: 'web',
                  is_default: 0,
                  is_custom: true,
                  lifecycle: 'permanent',
                  filters: { include_genres: [], exclude_genres: [] },
                  last_status: 'ok:2',
                  last_checked_at: '2026-12-01T12:00:00Z',
                },
              ],
              profile: {
                goodreads_url: goodreadsUrl,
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

            export function setCatalogAuditJobId(nextJobId: string | null) {
              catalogAuditJobId = nextJobId;
            }

            export function prepareRemoveReadScenario() {
              profileId = 'profile-remove-read';
              goodreadsUrl = 'https://www.goodreads.com/review/list_rss/42?shelf=read';
              readCount = 2;
              recentHistory = [
                {
                  id: 11,
                  title: 'Dune',
                  author: 'Frank Herbert',
                  rating: 5,
                  read_at: '2026-01-15',
                  source: 'manual',
                  created_at: '2026-01-15T00:00:00Z',
                },
                {
                  id: 12,
                  title: 'Left Hand of Darkness',
                  author: 'Ursula K. Le Guin',
                  rating: null,
                  read_at: '2026-01-10',
                  source: 'manual',
                  created_at: '2026-01-10T00:00:00Z',
                },
              ];
              extraBooks = [
                {
                  id: 711,
                  title: 'Dune',
                  author: 'Frank Herbert',
                  synopsis: 'Desert planet Arrakis.',
                  cover_url: '',
                  source_url: '',
                  published_on: '1965-08-01',
                  published_kind: 'published',
                  genres: ['Science Fiction'],
                  score: 90,
                  metadata_confidence: 0.95,
                  reason: 'Classic sci-fi.',
                  status: 'read',
                  source: 'Bookward Curated',
                  recommendation_run_id: 'run-lazy',
                },
              ];
            }

            export function setGoodreadsUrl(nextUrl: string) {
              goodreadsUrl = nextUrl;
            }
          </script>

          <ReaderPage {data} form={null} />
        `,
        "src/routes/__virtual_lazy_entry.ts": `
          import { flushSync, mount } from 'svelte';
          import LazyHost from './__virtual_LazyHost.svelte';

          const win = window as unknown as {
            __historyFetches: string[];
            __scoreQueries: string[];
            __jobPolls: string[];
            __catalogQualityPolls: number;
            __jobPayloads: Record<string, Record<string, unknown>>;
            __ratingJobId: string | null;
            __deleteRequests: Array<{ id: number; body: unknown }>;
            __failNextDeleteMessage: string | null;
          };
          win.__historyFetches = [];
          win.__scoreQueries = [];
          win.__jobPolls = [];
          win.__catalogQualityPolls = 0;
          win.__jobPayloads = {};
          win.__ratingJobId = null;
          win.__deleteRequests = [];
          win.__failNextDeleteMessage = null;
          let removedIds = new Set<number>();

          window.fetch = async (input, init) => {
            const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
            const parsed = new URL(rawUrl, 'http://bookward.test');
            const method = (init?.method ?? 'GET').toUpperCase();
            if (parsed.pathname.startsWith('/api/jobs/')) {
              const jobId = decodeURIComponent(parsed.pathname.slice('/api/jobs/'.length));
              win.__jobPolls.push(jobId);
              const payload = win.__jobPayloads[jobId] ?? {
                id: jobId,
                status: 'running',
              };
              return new Response(JSON.stringify(payload), {
                status: 200,
                headers: { 'content-type': 'application/json' },
              });
            }
            if (parsed.pathname === '/api/catalog-quality') {
              win.__catalogQualityPolls += 1;
              return new Response(
                JSON.stringify({
                  catalogQuality: {
                    total_candidates: 10,
                    verified_candidates: 10,
                    quarantined_candidates: 0,
                    pending_audit_candidates: 0,
                    due_recheck_candidates: 0,
                    audit: { status: 'completed', active: false },
                  },
                }),
                { status: 200, headers: { 'content-type': 'application/json' } },
              );
            }
            if (
              parsed.pathname === '/api/reading-history/12' &&
              (init?.method === 'PUT' || init?.method === 'PATCH')
            ) {
              return new Response(
                JSON.stringify({
                  ok: true,
                  item: { id: 12, rating: 4 },
                  job_id: win.__ratingJobId,
                }),
                { status: 200, headers: { 'content-type': 'application/json' } },
              );
            }
            if (
              parsed.pathname.startsWith('/api/reading-history/') &&
              method === 'DELETE'
            ) {
              const id = Number(
                parsed.pathname.slice('/api/reading-history/'.length),
              );
              if (!Number.isSafeInteger(id)) {
                return new Response('Not found', { status: 404 });
              }
              const body = init?.body ? JSON.parse(String(init.body)) : {};
              win.__deleteRequests.push({ id, body });
              if (win.__failNextDeleteMessage) {
                const message = win.__failNextDeleteMessage;
                win.__failNextDeleteMessage = null;
                return new Response(JSON.stringify({ detail: message }), {
                  status: 500,
                  headers: { 'content-type': 'application/json' },
                });
              }
              removedIds.add(id);
              const restoredStatus = body.target_status === 'shortlist' ? 'saved' : 'recommended';
              return new Response(
                JSON.stringify({
                  deleted_id: id,
                  id,
                  target_status: body.target_status ?? 'discover',
                  updated_candidate_ids: [700 + id],
                  restored_candidates: [{ id: 700 + id, status: restoredStatus }],
                  still_suppressed_by_other_read: false,
                  job_id: 1,
                }),
                { status: 200, headers: { 'content-type': 'application/json' } },
              );
            }
            if (parsed.pathname === '/api/reading-history' && method === 'GET') {
              const headers = new Headers(init?.headers);
              win.__historyFetches.push(headers.get('x-bookward-profile') ?? 'none');
              const items = [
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
              ].filter((item) => !removedIds.has(item.id));
              return new Response(
                JSON.stringify({ items }),
                { status: 200, headers: { 'content-type': 'application/json' } },
              );
            }
            if (parsed.pathname === '/api/reading-history/scores') {
              const headers = new Headers(init?.headers);
              win.__scoreQueries.push(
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

      document.querySelector('[data-card-action="details"]').click();
      for (let i = 0; i < 100 && !document.querySelector('[data-book-details]'); i++) {
        await new Promise((r) => setTimeout(r, 20));
      }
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
      openedModal: boolean;
      restoredAriaLabel: string | null;
    }>(`(async () => {
      window.__host.connectLibrarr();
      window.__flush();

      const shortlistBtn = Array.from(document.querySelectorAll('header nav button')).find(
        (b) => b.textContent?.includes('Shortlist'),
      );
      shortlistBtn.click();
      window.__flush();

      const findBtn = document.querySelector('button[aria-label^="Find:"]');
      findBtn.focus();
      findBtn.click();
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
        openedModal,
        restoredAriaLabel: document.activeElement?.getAttribute('aria-label') ?? null,
      };
    })()`);
    expect(librarrModalFocus).toEqual({
      openedModal: true,
      restoredAriaLabel: "Find: The Dispossessed by Ursula K. Le Guin",
    });

    // 3. Open Reading History (fetches once for profile-a + ?ids=12 only), switch away & back (cached, no re-fetch), then switch profile-b (re-fetches!)
    const historyTelemetry = await session.evaluate<{
      historyFetches: string[];
      scoreQueries: string[];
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
      readChip.click();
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
        historyFetches: window.__historyFetches,
        scoreQueries: window.__scoreQueries,
      };
    })()`);
    expect(historyTelemetry).toEqual({
      historyFetches: ["profile-a", "profile-b"],
      scoreQueries: ["profile-a:?ids=12", "profile-b:?ids=12"],
    });
  });

  it("coordinates one /api/jobs/{id} polling path across lazy SourcesView, SettingsView, and ReadingHistoryPanel with stale-action fencing", async () => {
    const result = await session.evaluate<{
      scanningWhileActive: boolean;
      refreshBtnDisabledWhileActive: boolean;
      updatedAfterSettle: boolean;
      refreshBtnEnabledAfterSettle: boolean;
      staleScanIgnoredAfterDisable: boolean;
      catalogQualityPollsWhileJobTracked: number;
      auditActiveClearedAfterJobSettles: boolean;
      ratingJobPolled: boolean;
      scoreRefreshedAfterRatingJob: boolean;
    }>(`(async () => {
      const SCAN_1 = '00000000-0000-4000-8000-000000000101';
      const SCAN_STALE = '00000000-0000-4000-8000-000000000102';
      const AUDIT_JOB = '00000000-0000-4000-8000-000000000103';
      const RATING_JOB = '00000000-0000-4000-8000-000000000104';

      const clickNav = (label) => {
        const btn = Array.from(document.querySelectorAll('header nav button')).find(
          (b) => b.textContent?.includes(label),
        );
        btn.click();
        window.__flush();
      };

      // 1. Open lazy SourcesView and trigger per-source refresh on source 7
      clickNav('Sources');
      for (let i = 0; i < 30 && !document.querySelector('form[action="?/refreshSource"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      window.__jobPayloads[SCAN_1] = { id: SCAN_1, kind: 'source:7', status: 'running' };
      window.__mockFormAction = async ({ action }) => {
        if (action.search === '?/refreshSource') {
          return {
            result: {
              type: 'success',
              status: 200,
              data: {
                message: 'Source scan queued.',
                pending: true,
                job_id: SCAN_1,
                source_id: 7,
              },
            },
          };
        }
        return null;
      };

      const refreshBtn = document.querySelector('form[action="?/refreshSource"] button');
      refreshBtn.click();
      await new Promise((r) => setTimeout(r, 30));
      const scanningWhileActive = Boolean(document.body.textContent?.includes('Scanning…'));
      const refreshBtnDisabledWhileActive =
        refreshBtn.getAttribute('aria-disabled') === 'true';

      // Settle SCAN_1 via /api/jobs/{id} with sourceUpsert delta
      window.__jobPayloads[SCAN_1] = {
        id: SCAN_1,
        kind: 'source:7',
        status: 'complete',
        result: {
          collected: 9,
          source: {
            id: 7,
            name: 'Reactor Magazine',
            label: 'Reactor Magazine',
            url: 'https://reactormag.com/feed',
            enabled: 1,
            kind: 'web',
            is_default: 0,
            is_custom: true,
            lifecycle: 'permanent',
            last_status: 'ok:9',
            last_scanned_at: '2026-12-02T12:05:00Z',
          },
        },
      };
      for (let i = 0; i < 40 && document.body.textContent?.includes('Scanning…'); i++) {
        await new Promise((r) => setTimeout(r, 80));
      }
      const updatedAfterSettle =
        !document.body.textContent?.includes('Scanning…') &&
        Boolean(document.body.textContent?.includes('Scanned Dec 2'));
      const refreshBtnEnabledAfterSettle =
        refreshBtn.getAttribute('aria-disabled') !== 'true';

      // 2. Start SCAN_STALE on source 7, then disable source 7 before SCAN_STALE settles -> stale scan must not re-enable source 7
      window.__jobPayloads[SCAN_STALE] = { id: SCAN_STALE, kind: 'source:7', status: 'running' };
      window.__mockFormAction = async ({ action }) => {
        if (action.search === '?/refreshSource') {
          return {
            result: {
              type: 'success',
              status: 200,
              data: { message: 'Source scan queued.', pending: true, job_id: SCAN_STALE, source_id: 7 },
            },
          };
        }
        if (action.search === '?/toggleSource') {
          return {
            result: {
              type: 'success',
              status: 200,
              data: {
                message: 'Source updated.',
                delta: {
                  sourcePatch: { id: 7, enabled: 0 },
                  sourceToggle: { id: 7, enabled: false },
                },
              },
            },
          };
        }
        return null;
      };
      document.querySelector('form[action="?/refreshSource"] button').click();
      await new Promise((r) => setTimeout(r, 30));
      document.querySelector('form[action="?/toggleSource"] button').click();
      await new Promise((r) => setTimeout(r, 30));

      window.__jobPayloads[SCAN_STALE] = {
        id: SCAN_STALE,
        kind: 'source:7',
        status: 'complete',
        result: {
          collected: 99,
          source: {
            id: 7,
            name: 'Reactor Magazine',
            label: 'Reactor Magazine',
            url: 'https://reactormag.com/feed',
            enabled: 1,
            kind: 'web',
            is_default: 0,
            is_custom: true,
            lifecycle: 'permanent',
            last_status: 'ok:99',
            last_scanned_at: '2026-12-10T12:10:00Z',
          },
        },
      };
      const pollsBeforeStaleSettle = window.__jobPolls.filter((id) => id === SCAN_STALE).length;
      for (
        let i = 0;
        i < 40 && window.__jobPolls.filter((id) => id === SCAN_STALE).length <= pollsBeforeStaleSettle;
        i++
      ) {
        await new Promise((r) => setTimeout(r, 80));
      }
      await new Promise((r) => setTimeout(r, 40));
      const staleScanIgnoredAfterDisable =
        !document.querySelector('form[action="?/refreshSource"]') &&
        !document.body.textContent?.includes('Scanned Dec 10');

      // 3. Open lazy SettingsView while catalogQuality.audit.job_id is tracked -> suppresses /api/catalog-quality polling
      window.__catalogQualityPolls = 0;
      window.__jobPayloads[AUDIT_JOB] = { id: AUDIT_JOB, kind: 'candidate_quality', status: 'running' };
      window.__host.setCatalogAuditJobId(AUDIT_JOB);
      window.__flush();
      clickNav('Settings');
      for (let i = 0; i < 30 && !document.querySelector('form[action="?/auditCatalog"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 60));
      const catalogQualityPollsWhileJobTracked = window.__catalogQualityPolls;

      window.__jobPayloads[AUDIT_JOB] = {
        id: AUDIT_JOB,
        kind: 'candidate_quality',
        status: 'complete',
        result: {
          remaining: 0,
          audited: 2,
          accepted: 2,
          quality_summary: {
            total_candidates: 10,
            verified_candidates: 10,
            quarantined_candidates: 0,
            pending_audit_candidates: 0,
            due_recheck_candidates: 0,
            audit: { status: 'completed', active: false, can_retry: false },
          },
        },
      };
      for (
        let i = 0;
        i < 40 && document.querySelector('form[action="?/auditCatalog"] button')?.disabled;
        i++
      ) {
        await new Promise((r) => setTimeout(r, 80));
      }
      const auditActiveClearedAfterJobSettles = !document.querySelector(
        'form[action="?/auditCatalog"] button',
      )?.disabled;

      // 4. Rate book 12 in ReadingHistoryPanel -> tracks RATING_JOB, polls /api/jobs/{id}, and refreshes /api/reading-history/scores on completion
      clickNav('History');
      const readChip = Array.from(document.querySelectorAll('section[aria-label="History filters"] button')).find(
        (b) => b.textContent?.includes('Read'),
      );
      readChip.click();
      for (let i = 0; i < 30 && !document.querySelector('section[aria-label="Read books"] article'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      window.__ratingJobId = RATING_JOB;
      window.__jobPayloads[RATING_JOB] = { id: RATING_JOB, kind: 'score', status: 'running' };
      ${OPEN_BOOK_DETAILS}
      await openDetails(12);
      const starBtn = document.querySelector('[data-rating-star="history-12-4"]');
      starBtn.click();
      for (let i = 0; i < 45 && !window.__jobPolls.includes(RATING_JOB); i++) {
        await new Promise((r) => setTimeout(r, 80));
      }
      const ratingJobPolled = window.__jobPolls.includes(RATING_JOB);
      const scoreCountBeforeSettle = window.__scoreQueries.length;
      window.__jobPayloads[RATING_JOB] = { id: RATING_JOB, kind: 'score', status: 'complete', result: { scored: 10 } };
      for (let i = 0; i < 45 && window.__scoreQueries.length <= scoreCountBeforeSettle; i++) {
        await new Promise((r) => setTimeout(r, 80));
      }
      const scoreRefreshedAfterRatingJob = window.__scoreQueries.length > scoreCountBeforeSettle;

      return {
        scanningWhileActive,
        refreshBtnDisabledWhileActive,
        updatedAfterSettle,
        refreshBtnEnabledAfterSettle,
        staleScanIgnoredAfterDisable,
        catalogQualityPollsWhileJobTracked,
        auditActiveClearedAfterJobSettles,
        ratingJobPolled,
        scoreRefreshedAfterRatingJob,
      };
    })()`);

    expect(result).toEqual({
      scanningWhileActive: true,
      refreshBtnDisabledWhileActive: true,
      updatedAfterSettle: true,
      refreshBtnEnabledAfterSettle: true,
      staleScanIgnoredAfterDisable: true,
      catalogQualityPollsWhileJobTracked: 0,
      auditActiveClearedAfterJobSettles: true,
      ratingJobPolled: true,
      scoreRefreshedAfterRatingJob: true,
    });
  }, 20_000);

  it("keeps RemoveReadModal focused on deletion choices, preserves state and focus on failure, and restores focus across History and Settings", async () => {
    const openAndCancelResult = await session.evaluate<{
      isModal: boolean;
      titleText: string | null;
      radioValues: string[];
      initialFocusOption: string | null;
      hasGoodreadsWarning: boolean;
      hasArticleInsideDialog: boolean;
      restoredTriggerOnCancel: string | null;
    }>(`(async () => {
      window.__host.prepareRemoveReadScenario();
      window.__flush();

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
      if (readChip?.getAttribute('aria-pressed') !== 'true') {
        readChip.click();
        window.__flush();
      }
      for (let i = 0; i < 30 && !document.querySelector('[data-remove-read-trigger="history-11"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      const trigger11 = document.querySelector('[data-remove-read-trigger="history-11"]');
      trigger11.focus();
      trigger11.click();
      window.__flush();

      for (let i = 0; i < 30 && !document.querySelector('dialog#remove-read-dialog[open]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 20));

      const dialog = document.querySelector('dialog#remove-read-dialog[open]');
      const isModal = Boolean(dialog && dialog.matches(':modal'));
      const titleText = dialog?.querySelector('#remove-read-title')?.textContent?.trim() ?? null;
      const radioValues = Array.from(dialog?.querySelectorAll('[role="radio"]') ?? []).map(
        (el) => el.getAttribute('data-remove-read-option') ?? '',
      );
      const initialFocusOption = document.activeElement?.getAttribute('data-remove-read-option') ?? null;
      const hasGoodreadsWarning = Boolean(dialog?.querySelector('[data-goodreads-sync-warning]'));
      const hasArticleInsideDialog = Boolean(dialog?.querySelector('article'));

      const cancelBtn = Array.from(dialog?.querySelectorAll('button') ?? []).find(
        (b) => b.textContent?.trim() === 'Cancel',
      );
      cancelBtn.click();
      window.__flush();
      for (let i = 0; i < 20 && document.querySelector('dialog#remove-read-dialog[open]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      return {
        isModal,
        titleText,
        radioValues,
        initialFocusOption,
        hasGoodreadsWarning,
        hasArticleInsideDialog,
        restoredTriggerOnCancel: document.activeElement?.getAttribute('data-remove-read-trigger') ?? null,
      };
    })()`);

    expect(openAndCancelResult).toEqual({
      isModal: true,
      titleText: "Remove from read",
      radioValues: ["discover", "shortlist"],
      initialFocusOption: "discover",
      hasGoodreadsWarning: true,
      hasArticleInsideDialog: false,
      restoredTriggerOnCancel: "history-11",
    });

    const failureRollbackResult = await session.evaluate<{
      hasGoodreadsWarning: boolean;
      dialogStillOpen: boolean;
      alertText: string | null;
      focusedSubmitButton: boolean;
      activeCardTriggers: string[];
      readChipText: string | null;
    }>(`(async () => {
      window.__host.setGoodreadsUrl('');
      window.__flush();
      window.__failNextDeleteMessage = 'Database write failed during read removal.';

      const trigger11 = document.querySelector('[data-remove-read-trigger="history-11"]');
      trigger11.focus();
      trigger11.click();
      window.__flush();
      for (let i = 0; i < 20 && !document.querySelector('dialog#remove-read-dialog[open]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      const dialog = document.querySelector('dialog#remove-read-dialog[open]');
      const hasGoodreadsWarning = Boolean(dialog?.querySelector('[data-goodreads-sync-warning]'));
      const shortlistRadio = dialog.querySelector('[data-remove-read-option="shortlist"]');
      shortlistRadio.click();
      window.__flush();

      const submitBtn = dialog.querySelector('[data-remove-read-submit]');
      submitBtn.focus();
      submitBtn.click();

      for (let i = 0; i < 30 && !dialog.querySelector('[role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 20));

      const activeCardTriggers = Array.from(
        document.querySelectorAll('section[aria-label="Read books"] [data-remove-read-trigger]'),
      )
        .filter((el) => !el.closest('[inert]'))
        .map((el) => el.getAttribute('data-remove-read-trigger') ?? '');
      const readChip = Array.from(document.querySelectorAll('section[aria-label="History filters"] button')).find(
        (b) => b.textContent?.includes('Read'),
      );

      return {
        hasGoodreadsWarning,
        dialogStillOpen: Boolean(document.querySelector('dialog#remove-read-dialog[open]')),
        alertText: dialog.querySelector('[role="alert"]')?.textContent?.trim() ?? null,
        focusedSubmitButton: Boolean(document.activeElement?.hasAttribute('data-remove-read-submit')),
        activeCardTriggers,
        readChipText: readChip?.textContent?.replace(/\\s+/g, ' ').trim() ?? null,
      };
    })()`);

    expect(failureRollbackResult).toEqual({
      hasGoodreadsWarning: false,
      dialogStillOpen: true,
      alertText: "Database write failed during read removal.",
      focusedSubmitButton: true,
      activeCardTriggers: ["history-11", "history-12"],
      readChipText: "Read (2)",
    });

    const confirmShortlistResult = await session.evaluate<{
      dialogClosed: boolean;
      deleteRequests: Array<{ id: number; body: unknown }>;
      activeCardTriggers: string[];
      focusedTrigger: string | null;
      readChipText: string | null;
      shortlistBadge: string | null;
    }>(`(async () => {
      const dialog = document.querySelector('dialog#remove-read-dialog[open]');
      dialog.querySelector('[data-remove-read-submit]').click();

      for (let i = 0; i < 30 && document.querySelector('dialog#remove-read-dialog[open]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));

      const activeCardTriggers = Array.from(
        document.querySelectorAll('section[aria-label="Read books"] [data-remove-read-trigger]'),
      )
        .filter((el) => !el.closest('[inert]'))
        .map((el) => el.getAttribute('data-remove-read-trigger') ?? '');
      const readChip = Array.from(document.querySelectorAll('section[aria-label="History filters"] button')).find(
        (b) => b.textContent?.includes('Read'),
      );
      const shortlistNav = Array.from(document.querySelectorAll('header nav button')).find(
        (b) => b.textContent?.includes('Shortlist'),
      );

      return {
        dialogClosed: !document.querySelector('dialog#remove-read-dialog[open]'),
        deleteRequests: window.__deleteRequests,
        activeCardTriggers,
        focusedTrigger: document.activeElement?.getAttribute('data-remove-read-trigger') ?? null,
        readChipText: readChip?.textContent?.replace(/\\s+/g, ' ').trim() ?? null,
        shortlistBadge: shortlistNav?.querySelector('.badge')?.textContent?.trim() ?? null,
      };
    })()`);

    expect(confirmShortlistResult).toEqual({
      dialogClosed: true,
      deleteRequests: [
        { id: 11, body: { target_status: "shortlist" } },
        { id: 11, body: { target_status: "shortlist" } },
      ],
      activeCardTriggers: ["history-12"],
      focusedTrigger: "history-12",
      readChipText: "Read (1)",
      shortlistBadge: "2",
    });

    const confirmRecentDiscoverResult = await session.evaluate<{
      lastDeleteRequest: { id: number; body: unknown };
      focusedId: string | null;
      activeRecentTriggers: string[];
    }>(`(async () => {
      const settingsBtn = Array.from(document.querySelectorAll('header nav button')).find(
        (b) => b.textContent?.includes('Settings'),
      );
      settingsBtn.click();
      window.__flush();
      document.getElementById('settings-tab-library').click();
      window.__flush();

      for (let i = 0; i < 30 && !document.querySelector('[data-remove-read-trigger="recent-12"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      const recentTrigger = document.querySelector('[data-remove-read-trigger="recent-12"]');
      recentTrigger.focus();
      recentTrigger.click();
      window.__flush();

      for (let i = 0; i < 20 && !document.querySelector('dialog#remove-read-dialog[open]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      const dialog = document.querySelector('dialog#remove-read-dialog[open]');
      dialog.querySelector('[data-remove-read-submit]').click();

      for (let i = 0; i < 30 && document.querySelector('dialog#remove-read-dialog[open]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));

      const activeRecentTriggers = Array.from(
        document.querySelectorAll('[aria-label="Recent reads"] [data-remove-read-trigger]'),
      )
        .filter((el) => !el.closest('[inert]'))
        .map((el) => el.getAttribute('data-remove-read-trigger') ?? '');

      return {
        lastDeleteRequest: window.__deleteRequests[window.__deleteRequests.length - 1],
        focusedId: document.activeElement?.id ?? null,
        activeRecentTriggers,
      };
    })()`);

    expect(confirmRecentDiscoverResult).toEqual({
      lastDeleteRequest: { id: 12, body: { target_status: "discover" } },
      focusedId: "recent-reads-view-history",
      activeRecentTriggers: [],
    });
  });
});

describe("rejected lazy chunk imports across Reading History, Librarr, and view boundaries", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const chunkFaultPlugin: Plugin = {
      name: "bookward-lazy-chunk-fault-injector",
      enforce: "post",
      transform(code, id) {
        if (id.endsWith("src/routes/+page.svelte")) {
          const rewritten = code.replace(
            /import\(\s*(['"])#lib\/components\/reader\/([A-Za-z0-9_]+)\.svelte\1\s*\)/g,
            (_match, quote: string, chunkName: string) =>
              `(typeof window !== "undefined" && typeof window.__loadReaderChunk === "function" ? window.__loadReaderChunk(${quote}${chunkName}${quote}, () => import(${quote}#lib/components/reader/${chunkName}.svelte${quote})) : import(${quote}#lib/components/reader/${chunkName}.svelte${quote}))`,
          );
          return rewritten === code ? null : { code: rewritten, map: null };
        }
        if (id.endsWith("src/lib/components/reader/SettingsView.svelte")) {
          const rewritten = code.replace(
            /import\(\s*(['"])\.\/([A-Za-z0-9_]+)\.svelte\1\s*\)/g,
            (_match, quote: string, chunkName: string) =>
              `(typeof window !== "undefined" && typeof window.__loadReaderChunk === "function" ? window.__loadReaderChunk(${quote}${chunkName}${quote}, () => import(${quote}./${chunkName}.svelte${quote})) : import(${quote}./${chunkName}.svelte${quote}))`,
          );
          return rewritten === code ? null : { code: rewritten, map: null };
        }
        return null;
      },
    };

    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_chunk_fault_entry.ts",
      plugins: [chunkFaultPlugin],
      files: {
        "src/routes/__virtual_ChunkFaultHost.svelte": `
          <script lang="ts">
            import ReaderPage from './+page.svelte';

            let {
              initialLibrarrConnected = 0,
              showNotice = false,
              coldStart = false,
              starterDemoRead = false,
              unhydratedSlices = false,
            }: {
              initialLibrarrConnected?: number;
              showNotice?: boolean;
              coldStart?: boolean;
              starterDemoRead?: boolean;
              unhydratedSlices?: boolean;
            } = $props();

            let librarrConnected = $derived(initialLibrarrConnected);

            const discoverBook = {
              id: 601,
              title: 'Ancillary Justice',
              author: 'Ann Leckie',
              synopsis: 'A warship AI in a human body.',
              cover_url: '',
              source_url: '',
              published_on: '2013-10-01',
              published_kind: 'published',
              genres: ['Science Fiction'],
              score: 96,
              metadata_confidence: 0.97,
              reason: 'Matches space opera favorites.',
              status: 'recommended',
              source: 'Bookward Curated',
              recommendation_run_id: 'run-fault',
            };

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
              recommendation_run_id: 'run-fault',
            };

            const data = $derived({
              user: {
                id: 1,
                username: 'reader',
                display_name: 'Reader',
                role: 'admin',
                profile_id: 'profile-fault',
                must_change_password: false,
                auth_methods: ['password'],
              },
              recommendation_run_id: 'run-fault',
              books: coldStart ? [] : [discoverBook, savedBook],
              recommendations_has_more: false,
              recommendation_genres: ['Science Fiction'],
              decisions: [],
              decisions_has_more: false,
              decision_genres: [],
              history: coldStart
                ? []
                : [
                    {
                      id: 11,
                      title: 'Dune',
                      author: 'Frank Herbert',
                      rating: 5,
                      read_at: '2026-01-15',
                      source: starterDemoRead ? 'demo' : 'manual',
                    },
                  ],
              readCount: coldStart ? 0 : 1,
              ...(starterDemoRead
                ? {
                    hydrated: {
                      discover: true,
                      saved: true,
                      decisions: true,
                      history: true,
                    },
                  }
                : unhydratedSlices
                  ? {
                      shortlistCount: 1,
                      hydrated: {
                        discover: true,
                        saved: false,
                        decisions: false,
                        history: false,
                      },
                    }
                  : {}),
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
              sources: [
                {
                  id: 7,
                  label: 'Speculative Review',
                  url: 'https://example.org/feed.xml',
                  kind: 'web',
                  lifecycle: 'permanent',
                  enabled: 1,
                  is_custom: 1,
                  last_scanned_at: '2026-06-01T10:00:00Z',
                  last_status: 'ok',
                  filters: { include_genres: [], exclude_genres: [] },
                },
              ],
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

            const form = $derived(
              showNotice ? { message: 'Preferences updated.' } : null,
            );
          </script>

          <ReaderPage {data} {form} />
        `,
        "src/routes/__virtual_chunk_fault_entry.ts": `
          import { flushSync, mount, unmount } from 'svelte';
          import { page } from '$app/state';
          import ChunkFaultHost from './__virtual_ChunkFaultHost.svelte';

          type FaultRule = {
            remainingFailures: number;
            delayMs: number;
            blurOnStart: boolean;
          };

          const faultRules = new Map<string, FaultRule>();
          const chunkAttempts: Record<string, number> = {};
          const unhandledRejections: string[] = [];

          window.addEventListener('error', (event) => {
            unhandledRejections.push(
              String(event.error?.message ?? event.message ?? event.error),
            );
          });
          window.addEventListener('unhandledrejection', (event) => {
            unhandledRejections.push(
              event.reason instanceof Error
                ? event.reason.message
                : String(event.reason),
            );
          });

          let customFetchHandler:
            | ((url: URL, init?: RequestInit) => Response | Promise<Response> | null)
            | null = null;

          window.fetch = async (input, init) => {
            const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
            const parsed = new URL(rawUrl, 'http://bookward.test');
            if (customFetchHandler) {
              const customResponse = await customFetchHandler(parsed, init);
              if (customResponse) return customResponse;
            }
            if (parsed.pathname === '/api/reading-history') {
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
                  ],
                }),
                { status: 200, headers: { 'content-type': 'application/json' } },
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
            if (parsed.pathname === '/api/authors/summary') {
              const authorName = parsed.searchParams.get('author') || 'Ann Leckie';
              return new Response(
                JSON.stringify({
                  display_name: authorName,
                  canonical_key: authorName.toLowerCase(),
                  followed: false,
                  muted: false,
                  read_count: 0,
                  average_rating: null,
                  upcoming_count: 0,
                  counts: { read: 0, shortlist: 0, discover: 1, past_decisions: 0 },
                  read: [],
                  shortlist: [],
                  discover: [],
                  past_decisions: [],
                }),
                { status: 200, headers: { 'content-type': 'application/json' } },
              );
            }
            return new Response(JSON.stringify({ ok: true }), {
              status: 200,
              headers: { 'content-type': 'application/json' },
            });
          };

          let currentInstance: Record<string, unknown> | null = null;

          function remount(
            url: string,
            props: {
              initialLibrarrConnected?: number;
              showNotice?: boolean;
              coldStart?: boolean;
              starterDemoRead?: boolean;
              unhydratedSlices?: boolean;
            } = {},
          ) {
            const target = document.getElementById('app')!;
            if (currentInstance) {
              unmount(currentInstance);
              currentInstance = null;
            }
            target.innerHTML = '';
            const resolved = new URL(url, 'http://bookward.test');
            window.history.replaceState({}, '', resolved);
            page.url = resolved;
            currentInstance = mount(ChunkFaultHost, { target, props });
            flushSync();
          }

          Object.assign(window, {
            __flush: flushSync,
            __remount: remount,
            __chunkAttempts: chunkAttempts,
            __unhandledRejections: unhandledRejections,
            __armChunkFailure: (
              name: string,
              options: { count?: number; delayMs?: number; blurOnStart?: boolean } = {},
            ) => {
              faultRules.set(name, {
                remainingFailures: options.count ?? 1,
                delayMs: options.delayMs ?? 10,
                blurOnStart: Boolean(options.blurOnStart),
              });
            },
            __clearChunkFailures: () => {
              faultRules.clear();
            },
            __setCustomFetch: (
              handler:
                | ((url: URL, init?: RequestInit) => Response | Promise<Response> | null)
                | null,
            ) => {
              customFetchHandler = handler;
            },
            __resetTelemetry: () => {
              faultRules.clear();
              customFetchHandler = null;
              for (const key of Object.keys(chunkAttempts)) {
                delete chunkAttempts[key];
              }
              unhandledRejections.length = 0;
            },
            __loadReaderChunk: async (name: string, loader: () => Promise<unknown>) => {
              chunkAttempts[name] = (chunkAttempts[name] ?? 0) + 1;
              const rule = faultRules.get(name);
              if (rule && rule.remainingFailures > 0) {
                rule.remainingFailures -= 1;
                if (rule.blurOnStart && document.activeElement instanceof HTMLElement) {
                  document.activeElement.blur();
                }
                if (rule.delayMs > 0) {
                  await new Promise((resolve) => setTimeout(resolve, rule.delayMs));
                }
                throw new TypeError(\`Failed to fetch dynamically imported module: \${name}\`);
              }
              return loader();
            },
          });

          remount('http://bookward.test/');
        `,
      },
    });
    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  it("handles rejected ReadingHistoryPanel imports and recovers via accessible retry across URL, chip, Settings link, and popstate entry points", async () => {
    // Entry point 1: Direct URL ?view=decisions&filter=read
    const directUrlOutcome = await session.evaluate<{
      attemptsAfterFailure: number;
      unhandled: string[];
      ariaBusy: string | null;
      alertText: string | null;
      politeStatusText: string | null;
      hasRetryButton: boolean;
      recoveredBookTitles: string[];
      attemptsAfterRetry: number;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__armChunkFailure('ReadingHistoryPanel', { count: 1, delayMs: 10 });
      window.__remount('http://bookward.test/?view=decisions&filter=read');

      for (let i = 0; i < 30 && !document.querySelector('section[aria-label="Read books"] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      // Wait extra ticks to verify the reactive $effect does not loop infinitely on failure
      await new Promise((r) => setTimeout(r, 40));

      const section = document.querySelector('section[aria-label="Read books"]');
      const alertEl = section?.querySelector('[role="alert"]');
      const retryBtn = Array.from(section?.querySelectorAll('button') ?? []).find((b) =>
        b.textContent?.includes('Try again'),
      );
      const politeRegions = Array.from(document.querySelectorAll('[role="status"]')).map(
        (el) => el.textContent?.trim() ?? '',
      );
      const attemptsAfterFailure = window.__chunkAttempts.ReadingHistoryPanel ?? 0;
      const ariaBusy = section?.getAttribute('aria-busy') ?? null;
      const alertText = alertEl?.textContent?.trim() ?? null;
      const hasRetryButton = Boolean(retryBtn);
      if (retryBtn) retryBtn.id = 'test-reading-history-retry';

      return {
        attemptsAfterFailure,
        unhandled: [...window.__unhandledRejections],
        ariaBusy,
        alertText,
        politeStatusText: politeRegions.find((t) => t.includes('Loading your read books')) ?? null,
        hasRetryButton,
        recoveredBookTitles: [],
        attemptsAfterRetry: 0,
      };
    })()`);

    const readingHistoryRetryAx = await session.getAxSummary("#test-reading-history-retry");
    expect(readingHistoryRetryAx.role).toBe("button");
    expect(readingHistoryRetryAx.name).toContain("Try again");

    const directUrlRetryOutcome = await session.evaluate<{
      unhandled: string[];
      recoveredBookTitles: string[];
      attemptsAfterRetry: number;
    }>(`(async () => {
      document.getElementById('test-reading-history-retry')?.click();
      for (let i = 0; i < 30 && !document.querySelector('section[aria-label="Read books"] article'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 20));

      const recoveredBookTitles = Array.from(
        document.querySelectorAll('section[aria-label="Read books"] article h2'),
      ).map((h) => h.textContent?.trim() ?? '');

      return {
        unhandled: [...window.__unhandledRejections],
        recoveredBookTitles,
        attemptsAfterRetry: window.__chunkAttempts.ReadingHistoryPanel ?? 0,
      };
    })()`);

    expect({
      ...directUrlOutcome,
      ...directUrlRetryOutcome,
    }).toEqual({
      attemptsAfterFailure: 1,
      unhandled: [],
      ariaBusy: null,
      alertText: "Reading history could not be loaded.",
      politeStatusText: null,
      hasRetryButton: true,
      recoveredBookTitles: ["Dune"],
      attemptsAfterRetry: 2,
    });

    // Entry point 2: History -> Read (1) filter chip
    const filterChipOutcome = await session.evaluate<{
      unhandled: string[];
      alertText: string | null;
      retryRole: string | null;
      recoveredCount: number;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__remount('http://bookward.test/?view=decisions');
      window.__armChunkFailure('ReadingHistoryPanel', { count: 1, delayMs: 10 });

      const readChip = Array.from(
        document.querySelectorAll('section[aria-label="History filters"] button'),
      ).find((b) => b.textContent?.includes('Read'));
      readChip.click();
      window.__flush();

      for (let i = 0; i < 30 && !document.querySelector('section[aria-label="Read books"] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 25));

      const section = document.querySelector('section[aria-label="Read books"]');
      const alertText = section?.querySelector('[role="alert"]')?.textContent?.trim() ?? null;
      const retryBtn = Array.from(section?.querySelectorAll('button') ?? []).find((b) =>
        b.textContent?.includes('Try again'),
      );
      const retryRole = retryBtn?.tagName === 'BUTTON' ? 'button' : null;

      retryBtn?.click();
      for (let i = 0; i < 30 && !document.querySelector('section[aria-label="Read books"] article'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      return {
        unhandled: [...window.__unhandledRejections],
        alertText,
        retryRole,
        recoveredCount: document.querySelectorAll('section[aria-label="Read books"] article').length,
      };
    })()`);

    expect(filterChipOutcome).toEqual({
      unhandled: [],
      alertText: "Reading history could not be loaded.",
      retryRole: "button",
      recoveredCount: 1,
    });

    // Entry point 3: Settings -> View full history (#recent-reads-view-history)
    const settingsLinkOutcome = await session.evaluate<{
      unhandled: string[];
      alertText: string | null;
      recoveredCount: number;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__remount('http://bookward.test/?view=settings');
      for (let i = 0; i < 30 && !document.getElementById('recent-reads-view-history'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      window.__armChunkFailure('ReadingHistoryPanel', { count: 1, delayMs: 10 });
      document.getElementById('recent-reads-view-history').click();
      window.__flush();

      for (let i = 0; i < 30 && !document.querySelector('section[aria-label="Read books"] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 25));

      const section = document.querySelector('section[aria-label="Read books"]');
      const alertText = section?.querySelector('[role="alert"]')?.textContent?.trim() ?? null;
      const retryBtn = Array.from(section?.querySelectorAll('button') ?? []).find((b) =>
        b.textContent?.includes('Try again'),
      );

      retryBtn?.click();
      for (let i = 0; i < 30 && !document.querySelector('section[aria-label="Read books"] article'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      return {
        unhandled: [...window.__unhandledRejections],
        alertText,
        recoveredCount: document.querySelectorAll('section[aria-label="Read books"] article').length,
      };
    })()`);

    expect(settingsLinkOutcome).toEqual({
      unhandled: [],
      alertText: "Reading history could not be loaded.",
      recoveredCount: 1,
    });

    // Entry point 4: Browser popstate into ?view=decisions&filter=read
    const popstateOutcome = await session.evaluate<{
      unhandled: string[];
      alertText: string | null;
      recoveredCount: number;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__remount('http://bookward.test/');
      window.__armChunkFailure('ReadingHistoryPanel', { count: 1, delayMs: 10 });

      const nextUrl = new URL('http://bookward.test/?view=decisions&filter=read');
      window.history.pushState({}, '', nextUrl);
      window.dispatchEvent(new PopStateEvent('popstate'));
      window.__flush();

      for (let i = 0; i < 30 && !document.querySelector('section[aria-label="Read books"] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 25));

      const section = document.querySelector('section[aria-label="Read books"]');
      const alertText = section?.querySelector('[role="alert"]')?.textContent?.trim() ?? null;
      const retryBtn = Array.from(section?.querySelectorAll('button') ?? []).find((b) =>
        b.textContent?.includes('Try again'),
      );

      retryBtn?.click();
      for (let i = 0; i < 30 && !document.querySelector('section[aria-label="Read books"] article'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      return {
        unhandled: [...window.__unhandledRejections],
        alertText,
        recoveredCount: document.querySelectorAll('section[aria-label="Read books"] article').length,
      };
    })()`);

    expect(popstateOutcome).toEqual({
      unhandled: [],
      alertText: "Reading history could not be loaded.",
      recoveredCount: 1,
    });

    // Entry point 5: Popstate teardown from focused ReadingHistoryPanel restores connected focus without state_unsafe_mutation or body focus theft on initial hydration
    const popstateFocusOutcome = await session.evaluate<{
      unhandled: string[];
      initialHydrationTag: string | null;
      focusedAfterHistoryPopstate: string | null;
      focusedHistoryFilterPressed: string | null;
      focusedAfterDiscoverPopstate: string | null;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__remount('http://bookward.test/?view=decisions');
      await new Promise((r) => setTimeout(r, 20));
      const initialHydrationTag = document.activeElement?.tagName ?? null;

      window.__remount('http://bookward.test/?view=decisions&filter=read');
      ${OPEN_BOOK_DETAILS}
      await openDetails(11);

      // Focus StarRating radio inside the open history Details dialog, then popstate to ?view=decisions (All filter)
      const duneFiveStar = document.querySelector('[data-rating-star="history-11-5"]');
      duneFiveStar.focus();
      window.history.pushState({}, '', new URL('http://bookward.test/?view=decisions'));
      window.dispatchEvent(new PopStateEvent('popstate'));
      window.__flush();
      await new Promise((r) => setTimeout(r, 25));

      const focusedAfterHistoryPopstate = document.activeElement?.textContent?.trim() ?? null;
      const focusedHistoryFilterPressed =
        document.activeElement?.closest('[aria-label="Filter history"]')
          ? document.activeElement.getAttribute('aria-pressed')
          : null;

      // Return to ReadingHistoryPanel, focus #reading-history-rating-filter, then popstate back to Discover (/)
      window.history.pushState({}, '', new URL('http://bookward.test/?view=decisions&filter=read'));
      window.dispatchEvent(new PopStateEvent('popstate'));
      window.__flush();
      for (let i = 0; i < 30 && !document.getElementById('reading-history-rating-filter'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      document.getElementById('reading-history-rating-filter').focus();
      window.history.pushState({}, '', new URL('http://bookward.test/'));
      window.dispatchEvent(new PopStateEvent('popstate'));
      window.__flush();
      await new Promise((r) => setTimeout(r, 25));

      const focusedAfterDiscoverPopstate =
        document.activeElement?.getAttribute('data-card-action') ?? null;

      return {
        unhandled: [...window.__unhandledRejections],
        initialHydrationTag,
        focusedAfterHistoryPopstate,
        focusedHistoryFilterPressed,
        focusedAfterDiscoverPopstate,
      };
    })()`);

    expect(popstateFocusOutcome).toEqual({
      unhandled: [],
      initialHydrationTag: "BODY",
      focusedAfterHistoryPopstate: "All",
      focusedHistoryFilterPressed: "true",
      focusedAfterDiscoverPopstate: "save",
    });
  });

  it("handles rejected Librarr imports across Discover, Shortlist, and Set up Librarr entry points with trigger focus restoration and accessible retry", async () => {
    // Entry point 1: Discover -> Find in Librarr (with blur during chunk load + consecutive retry failure + successful retry)
    const discoverLibrarrOutcome = await session.evaluate<{
      dialogMountedOnFailure: boolean;
      noticeInertOnFailure: boolean;
      restoredFocusFirstFailure: string | null;
      alertText: string | null;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__remount('http://bookward.test/', {
        initialLibrarrConnected: 1,
        showNotice: true,
      });
      window.__armChunkFailure('LibrarrModal', {
        count: 2,
        delayMs: 15,
        blurOnStart: true,
      });

      const discoverCard = document.querySelector('article[data-book-card="601"]');
      const findBtn = discoverCard.querySelector('button[data-card-action="librarr"]');
      findBtn.focus();
      findBtn.click();

      for (let i = 0; i < 30 && !discoverCard.querySelector('[role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 25));

      const dialogMountedOnFailure = Boolean(
        document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]'),
      );
      const noticeGroup = document.querySelector('[aria-label="Action success notification"]');
      const noticeInertOnFailure = Boolean(noticeGroup?.closest('[inert]'));
      const restoredFocusFirstFailure = document.activeElement?.getAttribute('aria-label') ?? null;
      const alertText = discoverCard.querySelector('[role="alert"]')?.textContent?.trim() ?? null;
      const firstRetryBtn = Array.from(discoverCard.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Try again'),
      );
      if (firstRetryBtn) firstRetryBtn.id = 'test-librarr-retry';

      return {
        dialogMountedOnFailure,
        noticeInertOnFailure,
        restoredFocusFirstFailure,
        alertText,
      };
    })()`);

    const librarrRetryAx = await session.getAxSummary("#test-librarr-retry");
    expect(librarrRetryAx.role).toBe("button");
    expect(librarrRetryAx.name).toContain("Try again");

    const discoverLibrarrRetryOutcome = await session.evaluate<{
      unhandled: string[];
      restoredFocusSecondFailure: string | null;
      openedOnRetry: boolean;
      alertClearedOnOpen: boolean;
      restoredFocusAfterClose: string | null;
    }>(`(async () => {
      const discoverCard = document.querySelector('article[data-book-card="601"]');
      const findBtn = discoverCard.querySelector('button[data-card-action="librarr"]');

      // Trigger first retry while second failure is still armed -> focus must return to the Librarr trigger again
      const firstRetryBtn = document.getElementById('test-librarr-retry');
      firstRetryBtn.focus();
      firstRetryBtn.click();

      for (let i = 0; i < 30 && (window.__chunkAttempts.LibrarrModal ?? 0) < 2; i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      for (let i = 0; i < 30 && document.activeElement !== findBtn; i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 20));
      const restoredFocusSecondFailure = document.activeElement?.getAttribute('aria-label') ?? null;

      // Trigger second retry -> succeeds, mounts dialog, and closing restores focus to original Librarr trigger
      const secondRetryBtn = Array.from(discoverCard.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Try again'),
      );
      secondRetryBtn.focus();
      secondRetryBtn.click();

      for (let i = 0; i < 30 && !document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
      const openedOnRetry = Boolean(dialog && dialog.matches(':modal'));
      const alertClearedOnOpen = !discoverCard.querySelector('[role="alert"]');

      dialog.querySelector('button[aria-label="Close Librarr search"]').click();
      for (let i = 0; i < 20 && document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      return {
        unhandled: [...window.__unhandledRejections],
        restoredFocusSecondFailure,
        openedOnRetry,
        alertClearedOnOpen,
        restoredFocusAfterClose: document.activeElement?.getAttribute('aria-label') ?? null,
      };
    })()`);

    expect({
      ...discoverLibrarrOutcome,
      ...discoverLibrarrRetryOutcome,
    }).toEqual({
      unhandled: [],
      dialogMountedOnFailure: false,
      noticeInertOnFailure: false,
      restoredFocusFirstFailure: "Find: Ancillary Justice by Ann Leckie",
      alertText: "Librarr search could not be loaded.",
      restoredFocusSecondFailure: "Find: Ancillary Justice by Ann Leckie",
      openedOnRetry: true,
      alertClearedOnOpen: true,
      restoredFocusAfterClose: "Find: Ancillary Justice by Ann Leckie",
    });

    // Entry point 2: Shortlist -> Find in Librarr
    const shortlistLibrarrOutcome = await session.evaluate<{
      unhandled: string[];
      restoredFocusOnFailure: string | null;
      alertText: string | null;
      openedOnRetry: boolean;
      restoredFocusAfterClose: string | null;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__remount('http://bookward.test/?view=saved', {
        initialLibrarrConnected: 1,
      });
      window.__armChunkFailure('LibrarrModal', {
        count: 1,
        delayMs: 15,
        blurOnStart: true,
      });

      const shortlistCard = document.querySelector('article[data-book-card="501"]');
      const findBtn = shortlistCard.querySelector('button[data-card-action="librarr"]');
      findBtn.focus();
      findBtn.click();

      for (let i = 0; i < 30 && !shortlistCard.querySelector('[role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 25));

      const restoredFocusOnFailure = document.activeElement?.getAttribute('aria-label') ?? null;
      const alertText = shortlistCard.querySelector('[role="alert"]')?.textContent?.trim() ?? null;
      const retryBtn = Array.from(shortlistCard.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Try again'),
      );
      retryBtn.click();

      for (let i = 0; i < 30 && !document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
      const openedOnRetry = Boolean(dialog && dialog.matches(':modal'));

      dialog.querySelector('button[aria-label="Close Librarr search"]').click();
      for (let i = 0; i < 20 && document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      return {
        unhandled: [...window.__unhandledRejections],
        restoredFocusOnFailure,
        alertText,
        openedOnRetry,
        restoredFocusAfterClose: document.activeElement?.getAttribute('aria-label') ?? null,
      };
    })()`);

    expect(shortlistLibrarrOutcome).toEqual({
      unhandled: [],
      restoredFocusOnFailure: "Find: The Dispossessed by Ursula K. Le Guin",
      alertText: "Librarr search could not be loaded.",
      openedOnRetry: true,
      restoredFocusAfterClose: "Find: The Dispossessed by Ursula K. Le Guin",
    });

    // Entry point 3: Shortlist -> Set up Librarr (goToLibrarrSettings when SettingsView chunk rejects)
    const setupLibrarrOutcome = await session.evaluate<{
      unhandled: string[];
      hasSettingsViewWrapper: boolean;
      headingText: string | null;
      alertText: string | null;
      attemptsAfterFailure: number;
      attemptsAfterRetry: number;
      focusedIdAfterRetry: string | null;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__remount('http://bookward.test/?view=saved', {
        initialLibrarrConnected: 0,
      });
      window.__armChunkFailure('SettingsView', { count: 5, delayMs: 15 });

      document.querySelector('[data-card-action="details"]').click();
      for (let i = 0; i < 100 && !document.querySelector('[data-book-details]'); i++) {
        await new Promise((r) => setTimeout(r, 20));
      }
      const setupBtn = document.querySelector('button[data-card-action="librarr-setup"]');
      setupBtn.focus();
      setupBtn.click();
      window.__flush();

      for (let i = 0; i < 30 && !document.querySelector('[data-view="settings"] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 40));
      const attemptsAfterFailure = window.__chunkAttempts.SettingsView ?? 0;

      const settingsWrapper = document.querySelector('[data-view="settings"]');
      const headingText = settingsWrapper?.querySelector('h1[data-view-heading]')?.textContent?.trim() ?? null;
      const alertText = settingsWrapper?.querySelector('[role="alert"]')?.textContent?.trim() ?? null;
      const retryBtn = Array.from(settingsWrapper?.querySelectorAll('button') ?? []).find((b) =>
        b.textContent?.includes('Try again'),
      );

      window.__clearChunkFailures();
      retryBtn?.click();
      for (let i = 0; i < 30 && !document.getElementById('librarr-settings'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 20));

      return {
        unhandled: [...window.__unhandledRejections],
        hasSettingsViewWrapper: Boolean(settingsWrapper),
        headingText,
        alertText,
        attemptsAfterFailure,
        attemptsAfterRetry: window.__chunkAttempts.SettingsView ?? 0,
        focusedIdAfterRetry: document.activeElement?.id ?? null,
      };
    })()`);

    expect(setupLibrarrOutcome).toEqual({
      unhandled: [],
      hasSettingsViewWrapper: true,
      headingText: "Settings.",
      alertText: "Settings could not be loaded.",
      attemptsAfterFailure: 1,
      attemptsAfterRetry: 2,
      focusedIdAfterRetry: "librarr-settings",
    });
  });

  it("handles rejected SourcesView and MarkReadModal chunk imports with coordinated view/card retry and focus restoration", async () => {
    const sourcesAndMarkReadOutcome = await session.evaluate<{
      unhandled: string[];
      sourcesAttemptsAfterFailure: number;
      sourcesAttemptsAfterRetry: number;
      sourcesAlertText: string | null;
      sourcesRecoveredHeading: string | null;
      markReadRestoredMenuTrigger: boolean;
      markReadAlertText: string | null;
      markReadOpenedOnRetry: boolean;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__remount('http://bookward.test/');
      window.__armChunkFailure('SourcesView', { count: 5, delayMs: 10 });

      const sourcesNavBtn = Array.from(document.querySelectorAll('header nav button')).find(
        (b) => b.textContent?.includes('Sources'),
      );
      sourcesNavBtn.click();
      window.__flush();

      for (let i = 0; i < 30 && !document.querySelector('[data-view="sources"] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 40));
      const sourcesAttemptsAfterFailure = window.__chunkAttempts.SourcesView ?? 0;

      const sourcesWrapper = document.querySelector('[data-view="sources"]');
      const sourcesAlertText = sourcesWrapper?.querySelector('[role="alert"]')?.textContent?.trim() ?? null;
      const sourcesRetryBtn = Array.from(sourcesWrapper?.querySelectorAll('button') ?? []).find(
        (b) => b.textContent?.includes('Try again'),
      );
      window.__clearChunkFailures();
      sourcesRetryBtn?.click();

      for (let i = 0; i < 30 && !document.body.textContent?.includes('Speculative Review'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const sourcesAttemptsAfterRetry = window.__chunkAttempts.SourcesView ?? 0;
      const sourcesRecoveredHeading =
        document.querySelector('[data-view="sources"] h1[data-view-heading]')?.textContent?.trim() ?? null;

      // Return to Discover, open card overflow menu, and trigger Mark Read while MarkReadModal chunk fails
      const discoverNavBtn = Array.from(document.querySelectorAll('header nav button')).find(
        (b) => b.textContent?.includes('Discover'),
      );
      discoverNavBtn.click();
      window.__flush();

      window.__armChunkFailure('MarkReadModal', { count: 1, delayMs: 10 });
      const menuTrigger = document.querySelector('button[aria-controls="read-menu-panel-601"]');
      menuTrigger.focus();
      menuTrigger.click();
      window.__flush();

      for (let i = 0; i < 30 && !document.querySelector('#read-menu-panel-601:not([hidden]) button[aria-label^="Mark Read:"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const menuMarkReadBtn = document.querySelector(
        '#read-menu-panel-601:not([hidden]) button[aria-label^="Mark Read:"]',
      );
      menuMarkReadBtn.focus();
      menuMarkReadBtn.click();

      const discoverCard = document.querySelector('article[data-book-card="601"]');
      for (let i = 0; i < 30 && !discoverCard.querySelector('[role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 20));

      const markReadRestoredMenuTrigger = document.activeElement === menuTrigger;
      const markReadAlertText = discoverCard.querySelector('[role="alert"]')?.textContent?.trim() ?? null;
      const markReadRetryBtn = Array.from(discoverCard.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Try again'),
      );
      markReadRetryBtn.click();

      for (let i = 0; i < 30 && !document.querySelector('dialog[open][aria-labelledby="mark-read-title"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const markReadOpenedOnRetry = Boolean(
        document.querySelector('dialog[open][aria-labelledby="mark-read-title"]'),
      );

      return {
        unhandled: [...window.__unhandledRejections],
        sourcesAttemptsAfterFailure,
        sourcesAttemptsAfterRetry,
        sourcesAlertText,
        sourcesRecoveredHeading,
        markReadRestoredMenuTrigger,
        markReadAlertText,
        markReadOpenedOnRetry,
      };
    })()`);

    expect(sourcesAndMarkReadOutcome).toEqual({
      unhandled: [],
      sourcesAttemptsAfterFailure: 1,
      sourcesAttemptsAfterRetry: 2,
      sourcesAlertText: "Sources could not be loaded.",
      sourcesRecoveredHeading: "Choose your sources.",
      markReadRestoredMenuTrigger: true,
      markReadAlertText: "Mark Read dialog could not be loaded.",
      markReadOpenedOnRetry: true,
    });

    // Cold-start Discover -> "Import reading history" (goToCsvImportSettings when SettingsView chunk rejects)
    const csvImportHandoffOutcome = await session.evaluate<{
      unhandled: string[];
      attemptsAfterFailure: number;
      attemptsAfterRetry: number;
      alertText: string | null;
      focusedIdAfterRetry: string | null;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__remount('http://bookward.test/', { coldStart: true });
      window.__armChunkFailure('SettingsView', { count: 5, delayMs: 15 });

      const importBtn = Array.from(document.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Import reading history'),
      );
      importBtn.focus();
      importBtn.click();
      window.__flush();

      for (let i = 0; i < 30 && !document.querySelector('[data-view="settings"] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 40));
      const attemptsAfterFailure = window.__chunkAttempts.SettingsView ?? 0;

      const settingsWrapper = document.querySelector('[data-view="settings"]');
      const alertText = settingsWrapper?.querySelector('[role="alert"]')?.textContent?.trim() ?? null;
      const retryBtn = Array.from(settingsWrapper?.querySelectorAll('button') ?? []).find((b) =>
        b.textContent?.includes('Try again'),
      );
      window.__clearChunkFailures();
      retryBtn?.click();

      for (let i = 0; i < 30 && !document.getElementById('csv-import-settings'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 20));

      return {
        unhandled: [...window.__unhandledRejections],
        attemptsAfterFailure,
        attemptsAfterRetry: window.__chunkAttempts.SettingsView ?? 0,
        alertText,
        focusedIdAfterRetry: document.activeElement?.id ?? null,
      };
    })()`);

    expect(csvImportHandoffOutcome).toEqual({
      unhandled: [],
      attemptsAfterFailure: 1,
      attemptsAfterRetry: 2,
      alertText: "Settings could not be loaded.",
      focusedIdAfterRetry: "csv-import-settings",
    });
  });

  it("handles rejected AuthorBacklistModal chunk imports with retry, focus recovery, and stale request invalidation", async () => {
    const discoverAuthorOutcome = await session.evaluate<{
      unhandled: string[];
      dialogMountedOnFailure: boolean;
      toastInertOnFailure: boolean;
      alertText: string | null;
      restoredFocusOnFailure: string | null;
      openedOnRetry: boolean;
      alertClearedOnOpen: boolean;
      modalHeadingText: string | null;
      restoredFocusAfterClose: string | null;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__remount('http://bookward.test/');
      window.__armChunkFailure('AuthorBacklistModal', {
        count: 1,
        delayMs: 15,
        blurOnStart: true,
      });

      const discoverCard = document.querySelector('article[data-book-card="601"]');
      const authorBtn = discoverCard.querySelector('button[data-author-backlist-trigger]');
      authorBtn.focus();
      authorBtn.click();

      for (let i = 0; i < 30 && !document.querySelector('[data-author-modal-chunk-error] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 25));

      const dialogMountedOnFailure = Boolean(
        document.querySelector('dialog[open][aria-labelledby="author-backlist-modal-title"]'),
      );
      const toastInertOnFailure = Boolean(
        document.querySelector('[data-sticky-toast-stack]')?.hasAttribute('inert'),
      );
      const errorBanner = document.querySelector('[data-author-modal-chunk-error]');
      const alertText = errorBanner?.querySelector('[role="alert"]')?.textContent?.trim() ?? null;
      const restoredFocusOnFailure = document.activeElement?.getAttribute('aria-label') ?? null;

      const retryBtn = Array.from(errorBanner?.querySelectorAll('button') ?? []).find((b) =>
        b.textContent?.includes('Try again'),
      );
      retryBtn.click();

      for (let i = 0; i < 30 && !document.querySelector('dialog[open][aria-labelledby="author-backlist-modal-title"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 20));

      const dialog = document.querySelector('dialog[open][aria-labelledby="author-backlist-modal-title"]');
      const openedOnRetry = Boolean(dialog && dialog.matches(':modal'));
      const alertClearedOnOpen = !document.querySelector('[data-author-modal-chunk-error]');
      const modalHeadingText = dialog?.querySelector('#author-backlist-modal-title')?.textContent?.trim() ?? null;

      dialog.querySelector('button[data-author-modal-close]').click();
      for (let i = 0; i < 20 && document.querySelector('dialog[open][aria-labelledby="author-backlist-modal-title"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 20));

      return {
        unhandled: [...window.__unhandledRejections],
        dialogMountedOnFailure,
        toastInertOnFailure,
        alertText,
        restoredFocusOnFailure,
        openedOnRetry,
        alertClearedOnOpen,
        modalHeadingText,
        restoredFocusAfterClose: document.activeElement?.getAttribute('aria-label') ?? null,
      };
    })()`);

    expect(discoverAuthorOutcome).toEqual({
      unhandled: [],
      dialogMountedOnFailure: false,
      toastInertOnFailure: false,
      alertText: "Author backlist could not be loaded.",
      restoredFocusOnFailure: "View backlist for Ann Leckie",
      openedOnRetry: true,
      alertClearedOnOpen: true,
      modalHeadingText: "Ann Leckie",
      restoredFocusAfterClose: "View backlist for Ann Leckie",
    });

    // Edge case: switching views while an AuthorBacklistModal import is pending invalidates the stale request
    const viewSwitchInvalidationOutcome = await session.evaluate<{
      unhandled: string[];
      staleAlertShown: boolean;
      staleDialogMounted: boolean;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__remount('http://bookward.test/');
      window.__armChunkFailure('AuthorBacklistModal', {
        count: 1,
        delayMs: 40,
      });

      const discoverCard = document.querySelector('article[data-book-card="601"]');
      const authorBtn = discoverCard.querySelector('button[data-author-backlist-trigger]');
      authorBtn.focus();
      authorBtn.click();

      const shortlistNavBtn = Array.from(document.querySelectorAll('header nav button')).find(
        (b) => b.textContent?.includes('Shortlist'),
      );
      shortlistNavBtn.click();
      window.__flush();

      await new Promise((r) => setTimeout(r, 90));

      return {
        unhandled: [...window.__unhandledRejections],
        staleAlertShown: Boolean(document.querySelector('[data-author-modal-chunk-error]')),
        staleDialogMounted: Boolean(
          document.querySelector('dialog[open][aria-labelledby="author-backlist-modal-title"]'),
        ),
      };
    })()`);

    expect(viewSwitchInvalidationOutcome).toEqual({
      unhandled: [],
      staleAlertShown: false,
      staleDialogMounted: false,
    });

    // Edge case: opener unmounts before chunk import rejects; focus falls back cleanly via resolveFocusTarget
    const detachedOpenerOutcome = await session.evaluate<{
      unhandled: string[];
      alertVisible: boolean;
      fallbackFocusedRetryButton: boolean;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__remount('http://bookward.test/');
      window.__armChunkFailure('AuthorBacklistModal', {
        count: 1,
        delayMs: 25,
        blurOnStart: true,
      });

      const discoverCard = document.querySelector('article[data-book-card="601"]');
      const authorBtn = discoverCard.querySelector('button[data-author-backlist-trigger]');
      authorBtn.focus();
      authorBtn.click();
      authorBtn.remove();

      for (let i = 0; i < 30 && !document.querySelector('[data-author-modal-chunk-error] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 25));

      const retryBtn = document.querySelector('[data-author-modal-chunk-error] button');
      return {
        unhandled: [...window.__unhandledRejections],
        alertVisible: Boolean(document.querySelector('[data-author-modal-chunk-error] [role="alert"]')),
        fallbackFocusedRetryButton: Boolean(retryBtn && document.activeElement === retryBtn),
      };
    })()`);

    expect(detachedOpenerOutcome).toEqual({
      unhandled: [],
      alertVisible: true,
      fallbackFocusedRetryButton: true,
    });
  });

  it("shows one Settings tab at a time and keeps unsaved input when switching tabs", async () => {
    const outcome = await session.evaluate<{
      first: string[];
      preferences: string[];
      draft: string;
    }>(`(async () => {
      window.__remount('http://bookward.test/?view=settings');
      for (let i = 0; i < 40 && !document.getElementById('settings-active-panel'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const open = (tab) => {
        document.getElementById('settings-tab-' + tab).click();
        window.__flush();
      };
      const visible = () =>
        Array.from(document.querySelectorAll('#settings-active-panel h2'))
          .filter((el) => el.getClientRects().length > 0)
          .map((el) => el.id);
      open('library');
      const first = visible();
      open('preferences');
      const preferences = visible();
      const input = document.getElementById('settings-mute-genre-input');
      input.value = 'horror';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      open('backup');
      open('preferences');
      return { first, preferences, draft: document.getElementById('settings-mute-genre-input').value };
    })()`);

    expect(outcome.first).toContain("settings-library-export-heading");
    expect(outcome.first).not.toContain("settings-backup-heading");
    expect(outcome.preferences).toEqual([
      "settings-snooze-heading",
      "settings-followed-authors-heading",
      "settings-muted-authors-heading",
      "settings-muted-series-heading",
      "settings-muted-genres-heading",
      "settings-content-warnings-heading",
    ]);
    expect(outcome.draft).toBe("horror");
  });

  it("promotes edited starter demo reads across Reading History and Settings and tracks history-delete score jobs", async () => {
    const promotionAndDeleteOutcome = await session.evaluate<{
      unhandled: string[];
      initialSourceOptions: string[];
      promotedSourceOptions: string[];
      settingsRecentReadCountBeforeDelete: number;
      polledJobIds: string[];
      deletedFromHistory: boolean;
    }>(`(async () => {
      const RATING_JOB_UUID = '880e8400-e29b-41d4-a716-446655440003';
      const DELETE_JOB_UUID = '990e8400-e29b-41d4-a716-446655440004';
      const polledJobIds = [];
      let historyItems = [
        {
          id: 11,
          title: 'Dune',
          author: 'Frank Herbert',
          rating: 5,
          read_at: '2026-01-15',
          source: 'demo',
          created_at: '2026-01-15T00:00:00Z',
          rank_score: 90,
          algorithm_score: 90,
          algorithm_explanation: ['Classic sci-fi'],
          metadata_confidence: 0.95,
        },
      ];

      window.__resetTelemetry();
      window.__setCustomFetch(async (parsed, init) => {
        const method = (init?.method || 'GET').toUpperCase();
        if (parsed.pathname === '/api/reading-history' && method === 'GET') {
          return new Response(JSON.stringify({ items: historyItems }), {
            status: 200,
            headers: { 'content-type': 'application/json' },
          });
        }
        if (parsed.pathname === '/api/reading-history/11' && method === 'PUT') {
          historyItems = historyItems.map((entry) => ({
            ...entry,
            rating: 4,
            source: 'manual_history',
          }));
          return new Response(
            JSON.stringify({
              item: {
                id: 11,
                title: 'Dune',
                author: 'Frank Herbert',
                rating: 4,
                read_at: '2026-01-15',
                source: 'manual_history',
              },
              job_id: RATING_JOB_UUID,
            }),
            { status: 200, headers: { 'content-type': 'application/json' } },
          );
        }
        if (parsed.pathname === '/api/reading-history/11' && method === 'DELETE') {
          historyItems = [];
          return new Response(
            JSON.stringify({
              deleted_id: 11,
              target_status: 'new',
              updated_candidate_ids: [],
              restored_candidates: [],
              still_suppressed_by_other_read: false,
              job_id: DELETE_JOB_UUID,
            }),
            { status: 200, headers: { 'content-type': 'application/json' } },
          );
        }
        if (parsed.pathname.startsWith('/api/jobs/')) {
          const jobId = parsed.pathname.slice('/api/jobs/'.length);
          polledJobIds.push(jobId);
          return new Response(
            JSON.stringify({
              id: jobId,
              kind: 'score',
              status: 'complete',
              progress: 1,
              result: { scored: 2 },
              error: null,
            }),
            { status: 200, headers: { 'content-type': 'application/json' } },
          );
        }
        return null;
      });

      window.__remount('http://bookward.test/?view=decisions&filter=read', {
        starterDemoRead: true,
      });

      for (let i = 0; i < 40 && !document.querySelector('section[aria-label="Read books"] article'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      document.querySelector('[data-reading-history-more-filters]').click();
      window.__flush();
      const getSourceFilterLabels = () => {
        const sourceSelect = document.getElementById('reading-history-source-filter');
        return Array.from(sourceSelect?.querySelectorAll('option') ?? [])
          .map((opt) => opt.textContent?.trim() ?? '')
          .filter((label) => label && label !== 'All sources');
      };

      const initialSourceOptions = getSourceFilterLabels();

      ${OPEN_BOOK_DETAILS}
      await openDetails(11);
      // Edit starter read rating in Details (5 -> 4 stars) -> server promotes demo -> manual_history and queues RATING_JOB_UUID:
      const fourStarBtn = document.querySelector('[data-rating-star="history-11-4"]');
      fourStarBtn?.click();

      for (let i = 0; i < 40 && !getSourceFilterLabels().includes('Past read added in Bookward'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const promotedSourceOptions = getSourceFilterLabels();

      // Wait for bounded tracker poll on RATING_JOB_UUID (1500ms interval):
      for (let i = 0; i < 45 && !polledJobIds.includes(RATING_JOB_UUID); i++) {
        await new Promise((r) => setTimeout(r, 60));
      }

      // Switch to Settings (pre-hydrated, so workspaceHistory reflects subscribeItemSource) and remove the read:
      const settingsNavBtn = Array.from(document.querySelectorAll('header nav button')).find(
        (b) => b.textContent?.includes('Settings'),
      );
      settingsNavBtn?.click();
      window.__flush();
      for (let i = 0; i < 40 && !document.querySelector('[data-remove-read-trigger="recent-11"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const settingsRecentReadCountBeforeDelete = document.querySelectorAll('[data-remove-read-trigger^="recent-"]').length;

      // Trigger Remove Read from Settings -> confirm removal -> verify DELETE_JOB_UUID is tracked and polled:
      document.querySelector('[data-remove-read-trigger="recent-11"]')?.click();
      for (let i = 0; i < 40 && !document.querySelector('[data-remove-read-submit]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      document.querySelector('[data-remove-read-submit]')?.click();

      for (let i = 0; i < 45 && !polledJobIds.includes(DELETE_JOB_UUID); i++) {
        await new Promise((r) => setTimeout(r, 60));
      }
      const deletedFromHistory = !document.querySelector('[data-remove-read-trigger="recent-11"]');

      return {
        unhandled: [...window.__unhandledRejections],
        initialSourceOptions,
        promotedSourceOptions,
        settingsRecentReadCountBeforeDelete,
        polledJobIds: [...new Set(polledJobIds)],
        deletedFromHistory,
      };
    })()`);

    expect(promotionAndDeleteOutcome).toEqual({
      unhandled: [],
      initialSourceOptions: ["Demo data"],
      promotedSourceOptions: ["Past read added in Bookward"],
      settingsRecentReadCountBeforeDelete: 1,
      polledJobIds: [
        "880e8400-e29b-41d4-a716-446655440003",
        "990e8400-e29b-41d4-a716-446655440004",
      ],
      deletedFromHistory: true,
    });
  });

  it("stops failed SourcesView and SettingsView chunk loads after one attempt on direct URLs, preserves chunk errors on same-view URL sync, and reconciles keyboard Enter focus", async () => {
    // 1. Direct URL ?view=sources with 2 armed chunk failures
    const sourcesFirstFailure = await session.evaluate<{
      attemptsAfterFailure: number;
      alertText: string | null;
      attemptsAfterSameViewPopstate: number;
      alertAfterSameViewPopstate: string | null;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__armChunkFailure('SourcesView', { count: 2, delayMs: 10 });
      window.__remount('http://bookward.test/?view=sources');

      for (let i = 0; i < 30 && !document.querySelector('[data-chunk-retry="sources"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 80));
      const attemptsAfterFailure = window.__chunkAttempts.SourcesView ?? 0;
      const alertText =
        document.querySelector('[data-view="sources"] [role="alert"]')?.textContent?.trim() ?? null;

      // Same-view URL sync must NOT clear sourcesChunkError or re-trigger loadSourcesView
      const sameViewUrl = new URL('http://bookward.test/?view=sources&probe=1');
      window.history.pushState({}, '', sameViewUrl);
      window.dispatchEvent(new PopStateEvent('popstate'));
      window.__flush();
      await new Promise((r) => setTimeout(r, 40));

      const retryBtn = document.querySelector('[data-chunk-retry="sources"]');
      retryBtn?.focus();

      return {
        attemptsAfterFailure,
        alertText,
        attemptsAfterSameViewPopstate: window.__chunkAttempts.SourcesView ?? 0,
        alertAfterSameViewPopstate:
          document.querySelector('[data-view="sources"] [role="alert"]')?.textContent?.trim() ?? null,
      };
    })()`);

    expect(sourcesFirstFailure).toEqual({
      attemptsAfterFailure: 1,
      alertText: "Sources could not be loaded.",
      attemptsAfterSameViewPopstate: 1,
      alertAfterSameViewPopstate: "Sources could not be loaded.",
    });

    // Press Enter on Try again -> fails 2nd time -> focus returns to remounted Try again button
    await session.pressKey("Enter");
    const sourcesSecondFailure = await session.evaluate<{
      attempts: number;
      focusedRetryButton: boolean;
      focusConnected: boolean;
    }>(`(async () => {
      for (let i = 0; i < 30 && (window.__chunkAttempts.SourcesView ?? 0) < 2; i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      for (let i = 0; i < 30 && !document.querySelector('[data-chunk-retry="sources"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));
      const retryBtn = document.querySelector('[data-chunk-retry="sources"]');
      return {
        attempts: window.__chunkAttempts.SourcesView ?? 0,
        focusedRetryButton: Boolean(retryBtn && document.activeElement === retryBtn),
        focusConnected: Boolean(document.activeElement && document.activeElement !== document.body && document.activeElement.isConnected),
      };
    })()`);
    expect(sourcesSecondFailure).toEqual({
      attempts: 2,
      focusedRetryButton: true,
      focusConnected: true,
    });

    // Press Enter again -> recovers SourcesView and moves focus inside [data-view="sources"]
    await session.pressKey("Enter");
    const sourcesRecovered = await session.evaluate<{
      attempts: number;
      focusInsideSourcesView: boolean;
    }>(`(async () => {
      for (let i = 0; i < 30 && !document.body.textContent?.includes('Speculative Review'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));
      const wrapper = document.querySelector('[data-view="sources"]');
      return {
        attempts: window.__chunkAttempts.SourcesView ?? 0,
        focusInsideSourcesView: Boolean(
          wrapper &&
            document.activeElement &&
            document.activeElement !== document.body &&
            document.activeElement.isConnected &&
            wrapper.contains(document.activeElement),
        ),
      };
    })()`);
    expect(sourcesRecovered).toEqual({
      attempts: 3,
      focusInsideSourcesView: true,
    });

    // 2. Direct URL ?view=settings with 2 armed chunk failures
    const settingsFirstFailure = await session.evaluate<{
      attemptsAfterFailure: number;
      alertText: string | null;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__armChunkFailure('SettingsView', { count: 2, delayMs: 10 });
      window.__remount('http://bookward.test/?view=settings');

      for (let i = 0; i < 30 && !document.querySelector('[data-chunk-retry="settings"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 80));
      document.querySelector('[data-chunk-retry="settings"]')?.focus();
      return {
        attemptsAfterFailure: window.__chunkAttempts.SettingsView ?? 0,
        alertText:
          document.querySelector('[data-view="settings"] [role="alert"]')?.textContent?.trim() ?? null,
      };
    })()`);

    expect(settingsFirstFailure).toEqual({
      attemptsAfterFailure: 1,
      alertText: "Settings could not be loaded.",
    });

    await session.pressKey("Enter");
    const settingsSecondFailure = await session.evaluate<{
      attempts: number;
      focusedRetryButton: boolean;
    }>(`(async () => {
      for (let i = 0; i < 30 && (window.__chunkAttempts.SettingsView ?? 0) < 2; i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      for (let i = 0; i < 30 && !document.querySelector('[data-chunk-retry="settings"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));
      const retryBtn = document.querySelector('[data-chunk-retry="settings"]');
      return {
        attempts: window.__chunkAttempts.SettingsView ?? 0,
        focusedRetryButton: Boolean(retryBtn && document.activeElement === retryBtn),
      };
    })()`);
    expect(settingsSecondFailure).toEqual({
      attempts: 2,
      focusedRetryButton: true,
    });

    await session.pressKey("Enter");
    const settingsRecovered = await session.evaluate<{
      attempts: number;
      focusInsideSettingsView: boolean;
    }>(`(async () => {
      for (let i = 0; i < 30 && !document.getElementById('recent-reads-view-history'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));
      const wrapper = document.querySelector('[data-view="settings"]');
      return {
        attempts: window.__chunkAttempts.SettingsView ?? 0,
        focusInsideSettingsView: Boolean(
          wrapper &&
            document.activeElement &&
            document.activeElement !== document.body &&
            document.activeElement.isConnected &&
            wrapper.contains(document.activeElement),
        ),
      };
    })()`);
    expect(settingsRecovered).toEqual({
      attempts: 3,
      focusInsideSettingsView: true,
    });
  });

  it("preserves keyboard Enter focus across all six retry controls, normalizes offline TypeError across all eight fetch paths, and exposes aria-busy on Discover More options", async () => {
    // 1. Discover More options aria-busy="true" while MarkReadModal loads
    const discoverOverflowBusy = await session.evaluate<{
      ariaBusyWhileLoading: string | null;
      ariaBusyAfterModalOpen: string | null;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__remount('http://bookward.test/');
      let releaseMarkRead = null;
      const origLoader = window.__loadReaderChunk;
      window.__loadReaderChunk = async (name, loader) => {
        if (name === 'MarkReadModal') {
          await new Promise((resolve) => {
            releaseMarkRead = resolve;
          });
        }
        return origLoader(name, loader);
      };
      try {
        const menuTrigger = document.querySelector('button[aria-controls="read-menu-panel-601"]');
        menuTrigger.focus();
        menuTrigger.click();
        window.__flush();
        for (let i = 0; i < 20 && !document.querySelector('#read-menu-panel-601:not([hidden]) button'); i++) {
          await new Promise((r) => setTimeout(r, 10));
        }
        document.querySelector('#read-menu-panel-601:not([hidden]) button').click();
        window.__flush();
        await new Promise((r) => setTimeout(r, 15));
        const ariaBusyWhileLoading = menuTrigger.getAttribute('aria-busy');
        releaseMarkRead?.();
        for (let i = 0; i < 30 && !document.querySelector('dialog[open][aria-labelledby="mark-read-title"]'); i++) {
          await new Promise((r) => setTimeout(r, 15));
        }
        const ariaBusyAfterModalOpen = menuTrigger.getAttribute('aria-busy');
        document.querySelector('dialog[open][aria-labelledby="mark-read-title"] button[aria-label="Close"]')?.click();
        return { ariaBusyWhileLoading, ariaBusyAfterModalOpen };
      } finally {
        window.__loadReaderChunk = origLoader;
      }
    })()`);
    expect(discoverOverflowBusy).toEqual({
      ariaBusyWhileLoading: "true",
      ariaBusyAfterModalOpen: null,
    });

    // 2. Retry #1 (Shortlist slice hydration) + Path #1 (/api/overview offline TypeError)
    const savedSliceFail1 = await session.evaluate<{
      alertText: string | null;
      hasFailedToFetch: boolean;
    }>(`(async () => {
      window.__resetTelemetry();
      let overviewFailures = 2;
      window.__setCustomFetch(async (parsed) => {
        if (parsed.pathname === '/api/overview') {
          if (overviewFailures > 0) {
            overviewFailures -= 1;
            throw new TypeError('Failed to fetch');
          }
          return new Response(
            JSON.stringify({
              books: [
                {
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
                  recommendation_run_id: '',
                },
              ],
              shortlistCount: 1,
            }),
            { status: 200, headers: { 'content-type': 'application/json' } },
          );
        }
        return null;
      });
      window.__remount('http://bookward.test/?view=saved', { unhydratedSlices: true });
      for (let i = 0; i < 30 && !document.querySelector('[data-slice-retry="saved"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      document.querySelector('[data-slice-retry="saved"]')?.focus();
      return {
        alertText: document.querySelector('[data-view="recommendations"] [role="alert"]')?.textContent?.trim() ?? null,
        hasFailedToFetch: Boolean(document.body.textContent?.includes('Failed to fetch')),
      };
    })()`);
    expect(savedSliceFail1).toEqual({
      alertText: "Your shortlist could not be loaded.",
      hasFailedToFetch: false,
    });

    await session.pressKey("Enter");
    const savedSliceFail2 = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 30 && !document.querySelector('[data-slice-retry="saved"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));
      const retryBtn = document.querySelector('[data-slice-retry="saved"]');
      return Boolean(retryBtn && document.activeElement === retryBtn && retryBtn.isConnected);
    })()`);
    expect(savedSliceFail2).toBe(true);

    await session.pressKey("Enter");
    const savedSliceRecovered = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 30 && !document.querySelector('article[data-book-card="501"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));
      const card = document.querySelector('article[data-book-card="501"]');
      return Boolean(
        card &&
          document.activeElement &&
          document.activeElement !== document.body &&
          document.activeElement.isConnected &&
          card.contains(document.activeElement),
      );
    })()`);
    expect(savedSliceRecovered).toBe(true);

    // 3. Retry #2 (Settings Recent reads slice hydration) + Paths #6, #7, #8 (LLM catalog, local LLM models, digest preview offline TypeErrors)
    const settingsOfflineAndRetry1 = await session.evaluate<{
      recentReadsAlert: string | null;
      llmCatalogAlert: string | null;
      llmLocalAlert: string | null;
      digestPreviewAlert: string | null;
      hasFailedToFetch: boolean;
    }>(`(async () => {
      window.__resetTelemetry();
      let settingsOverviewFailures = 2;
      window.__setCustomFetch(async (parsed) => {
        if (parsed.pathname === '/api/overview') {
          if (settingsOverviewFailures > 0) {
            settingsOverviewFailures -= 1;
            throw new TypeError('Failed to fetch');
          }
          return new Response(
            JSON.stringify({
              history: [
                {
                  id: 11,
                  title: 'Dune',
                  author: 'Frank Herbert',
                  rating: 5,
                  read_at: '2026-01-15',
                  source: 'manual',
                },
              ],
            }),
            { status: 200, headers: { 'content-type': 'application/json' } },
          );
        }
        if (parsed.pathname === '/api/llm/models' || parsed.pathname === '/api/digest/preview') {
          throw new TypeError('Failed to fetch');
        }
        return null;
      });

      window.__remount('http://bookward.test/?view=settings', { unhydratedSlices: true });
      for (let i = 0; i < 30 && !document.querySelector('[data-slice-retry="settings"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      const modeSelect = document.querySelector('select[name="mode"]');
      if (modeSelect) {
        modeSelect.value = 'cloud';
        modeSelect.dispatchEvent(new Event('change', { bubbles: true }));
        window.__flush();
      }
      await new Promise((r) => setTimeout(r, 15));

      // Trigger models.dev catalog (GET /api/llm/models)
      const catalogBtn = Array.from(document.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Load models.dev catalog'),
      );
      catalogBtn?.click();
      await new Promise((r) => setTimeout(r, 25));
      const alertsAfterCatalog = Array.from(document.querySelectorAll('[role="alert"]')).map(
        (el) => el.textContent?.trim() ?? '',
      );

      // Switch LLM mode to ollama and trigger local models discovery (/api/llm/models?mode=ollama)
      if (modeSelect) {
        modeSelect.value = 'ollama';
        modeSelect.dispatchEvent(new Event('change', { bubbles: true }));
        window.__flush();
      }
      await new Promise((r) => setTimeout(r, 15));
      const localBtn = Array.from(document.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Load installed models'),
      );
      localBtn?.click();
      await new Promise((r) => setTimeout(r, 25));

      // Trigger digest preview (/api/digest/preview)
      const digestBtn = Array.from(document.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Preview matching books'),
      );
      digestBtn?.click();
      await new Promise((r) => setTimeout(r, 25));

      const allAlerts = Array.from(document.querySelectorAll('[role="alert"]')).map(
        (el) => el.textContent?.trim() ?? '',
      );
      document.querySelector('[data-slice-retry="settings"]')?.focus();

      return {
        recentReadsAlert:
          document.querySelector('section[aria-label="Recent reads"] [role="alert"]')?.textContent?.trim() ?? null,
        llmCatalogAlert: alertsAfterCatalog.find((t) => t.includes('models.dev')) ?? null,
        llmLocalAlert: allAlerts.find((t) => t.includes('discover models from endpoint')) ?? null,
        digestPreviewAlert: allAlerts.find((t) => t.includes('digest preview')) ?? null,
        hasFailedToFetch: Boolean(document.body.textContent?.includes('Failed to fetch')),
      };
    })()`);

    expect(settingsOfflineAndRetry1).toEqual({
      recentReadsAlert: "Recent reads could not be loaded.",
      llmCatalogAlert: "Could not load models.dev catalog.",
      llmLocalAlert: "Could not discover models from endpoint.",
      digestPreviewAlert: "Could not load digest preview.",
      hasFailedToFetch: false,
    });

    await session.pressKey("Enter");
    const settingsSliceFail2 = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 30 && !document.querySelector('[data-slice-retry="settings"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));
      const retryBtn = document.querySelector('[data-slice-retry="settings"]');
      return Boolean(retryBtn && document.activeElement === retryBtn && retryBtn.isConnected);
    })()`);
    expect(settingsSliceFail2).toBe(true);

    await session.pressKey("Enter");
    const settingsSliceRecovered = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 30 && !document.querySelector('[data-remove-read-trigger="recent-11"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));
      const section = document.querySelector('section[aria-label="Recent reads"]');
      return Boolean(
        section &&
          document.activeElement &&
          document.activeElement !== document.body &&
          document.activeElement.isConnected &&
          section.contains(document.activeElement),
      );
    })()`);
    expect(settingsSliceRecovered).toBe(true);

    // 4. Retry #3 (History queried decisions empty-view retry) + Path #2 (/api/recommendations offline TypeError)
    const decisionsFail1 = await session.evaluate<{
      alertText: string | null;
      hasFailedToFetch: boolean;
    }>(`(async () => {
      window.__resetTelemetry();
      let recFailures = 2;
      window.__setCustomFetch(async (parsed) => {
        if (parsed.pathname === '/api/recommendations') {
          if (recFailures > 0) {
            recFailures -= 1;
            throw new TypeError('Failed to fetch');
          }
          return new Response(
            JSON.stringify({
              items: [
                {
                  id: 701,
                  title: 'Left Hand of Darkness',
                  author: 'Ursula K. Le Guin',
                  synopsis: 'Winter planet envoy.',
                  cover_url: '',
                  source_url: '',
                  published_on: '1969-03-01',
                  published_kind: 'published',
                  genres: ['Science Fiction'],
                  score: 91,
                  metadata_confidence: 0.95,
                  reason: 'Deferred classic.',
                  status: 'maybe_later',
                  defer_until: '2199-01-01',
                  source: 'Bookward Curated',
                  recommendation_run_id: '',
                },
              ],
            }),
            { status: 200, headers: { 'content-type': 'application/json' } },
          );
        }
        return null;
      });
      window.__remount('http://bookward.test/?view=decisions&filter=waiting');
      for (let i = 0; i < 30 && !document.querySelector('[data-empty-view-retry="decisions"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      document.querySelector('[data-empty-view-retry="decisions"]')?.focus();
      return {
        alertText: document.querySelector('[data-view="recommendations"] [role="alert"]')?.textContent?.trim() ?? null,
        hasFailedToFetch: Boolean(document.body.textContent?.includes('Failed to fetch')),
      };
    })()`);
    expect(decisionsFail1).toEqual({
      alertText: "Past decisions could not be loaded.",
      hasFailedToFetch: false,
    });

    await session.pressKey("Enter");
    const decisionsFail2 = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 30 && !document.querySelector('[data-empty-view-retry="decisions"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));
      const retryBtn = document.querySelector('[data-empty-view-retry="decisions"]');
      return Boolean(retryBtn && document.activeElement === retryBtn && retryBtn.isConnected);
    })()`);
    expect(decisionsFail2).toBe(true);

    await session.pressKey("Enter");
    const decisionsRecovered = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 30 && !document.querySelector('article[data-book-card="701"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));
      const card = document.querySelector('article[data-book-card="701"]');
      return Boolean(
        card &&
          document.activeElement &&
          document.activeElement !== document.body &&
          document.activeElement.isConnected &&
          card.contains(document.activeElement),
      );
    })()`);
    expect(decisionsRecovered).toBe(true);

    // 5. Retries #4 & #5 (Reading History load retry & Retry scoring) + Paths #3 & #4 (/api/reading-history & /api/reading-history/scores offline TypeError + punctuated score copy)
    const historyLoadFail1 = await session.evaluate<{
      alertText: string | null;
      hasFailedToFetch: boolean;
    }>(`(async () => {
      window.__resetTelemetry();
      let historyFailures = 2;
      let scoreFailures = 2;
      window.__setCustomFetch(async (parsed) => {
        if (parsed.pathname === '/api/reading-history') {
          if (historyFailures > 0) {
            historyFailures -= 1;
            throw new TypeError('Failed to fetch');
          }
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
          if (scoreFailures > 0) {
            scoreFailures -= 1;
            throw new TypeError('Failed to fetch');
          }
          return new Response(
            JSON.stringify({
              scores: [
                {
                  id: 11,
                  algorithm_score: 92.5,
                  algorithm_explanation: ['Matches sci-fi'],
                  metadata_confidence: 0.95,
                },
              ],
            }),
            { status: 200, headers: { 'content-type': 'application/json' } },
          );
        }
        return null;
      });

      window.__remount('http://bookward.test/?view=decisions&filter=read');
      for (let i = 0; i < 30 && !document.querySelector('[data-reading-history-retry]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      document.querySelector('[data-reading-history-retry]')?.focus();
      return {
        alertText: document.querySelector('section[aria-label="Read books"] [role="alert"]')?.textContent?.trim() ?? null,
        hasFailedToFetch: Boolean(document.body.textContent?.includes('Failed to fetch')),
      };
    })()`);
    expect(historyLoadFail1).toEqual({
      alertText: "Reading history could not be loaded.",
      hasFailedToFetch: false,
    });

    await session.pressKey("Enter");
    const historyLoadFail2 = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 30 && !document.querySelector('[data-reading-history-retry]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));
      const retryBtn = document.querySelector('[data-reading-history-retry]');
      return Boolean(retryBtn && document.activeElement === retryBtn && retryBtn.isConnected);
    })()`);
    expect(historyLoadFail2).toBe(true);

    // Press Enter again -> Reading History loads items, and initial score request fails (#1) -> focus moves into Read books section
    await session.pressKey("Enter");
    const historyRecoveredAndScoreFail1 = await session.evaluate<{
      focusInsideReadSection: boolean;
      scoreAlertText: string | null;
      hasFailedToFetch: boolean;
    }>(`(async () => {
      for (let i = 0; i < 30 && !document.querySelector('[data-reading-history-score-retry]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));
      const section = document.querySelector('section[aria-label="Read books"]');
      const focusInsideReadSection = Boolean(
        section &&
          document.activeElement &&
          document.activeElement !== document.body &&
          document.activeElement.isConnected &&
          section.contains(document.activeElement),
      );
      const scoreAlertText = section?.querySelector('[role="alert"]')?.textContent?.trim() ?? null;
      document.querySelector('[data-reading-history-score-retry]')?.focus();
      return {
        focusInsideReadSection,
        scoreAlertText,
        hasFailedToFetch: Boolean(document.body.textContent?.includes('Failed to fetch')),
      };
    })()`);
    expect(historyRecoveredAndScoreFail1).toEqual({
      focusInsideReadSection: true,
      scoreAlertText: "Reading history scores could not be loaded. Scores loaded for 0 of 1 books.",
      hasFailedToFetch: false,
    });

    // Press Enter on Retry scoring -> fails 2nd time -> focus returns to Retry scoring button
    await session.pressKey("Enter");
    const scoreFail2 = await session.evaluate<boolean>(`(async () => {
      for (let i = 0; i < 30 && !document.querySelector('[data-reading-history-score-retry]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));
      const retryBtn = document.querySelector('[data-reading-history-score-retry]');
      return Boolean(retryBtn && document.activeElement === retryBtn && retryBtn.isConnected);
    })()`);
    expect(scoreFail2).toBe(true);

    // Press Enter on Retry scoring again -> succeeds -> focus moves into Read books content
    await session.pressKey("Enter");
    const scoreRecovered = await session.evaluate<{
      focusInsideReadSection: boolean;
      hasScoreText: boolean;
    }>(`(async () => {
      for (let i = 0; i < 30 && !document.body.textContent?.includes('92.5 / 100'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 30));
      const section = document.querySelector('section[aria-label="Read books"]');
      return {
        focusInsideReadSection: Boolean(
          section &&
            document.activeElement &&
            document.activeElement !== document.body &&
            document.activeElement.isConnected &&
            section.contains(document.activeElement),
        ),
        hasScoreText: Boolean(section?.textContent?.includes('92.5 / 100')),
      };
    })()`);
    expect(scoreRecovered).toEqual({
      focusInsideReadSection: true,
      hasScoreText: true,
    });

    // 6. Retry #6 (LibrarrModal Retry) + Path #5 (/api/librarr/search/stream offline TypeError) + modal focus containment mid-flight, on failure, and on recovery
    const librarrFail1 = await session.evaluate<{
      alertText: string | null;
      hasFailedToFetch: boolean;
    }>(`(async () => {
      window.__resetTelemetry();
      let librarrFailures = 2;
      window.__setCustomFetch(async (parsed) => {
        if (parsed.pathname === '/api/librarr/search/stream') {
          if (librarrFailures > 0) {
            const delay = librarrFailures === 1 ? 35 : 5;
            librarrFailures -= 1;
            await new Promise((r) => setTimeout(r, delay));
            throw new TypeError('Failed to fetch');
          }
          return new Response('Not found', { status: 404 });
        }
        if (parsed.pathname === '/api/librarr/search') {
          return new Response(
            JSON.stringify({
              results: [
                {
                  id: 'lib-601',
                  title: 'Ancillary Justice',
                  author: 'Ann Leckie',
                  format: 'EPUB',
                  score: 98,
                  download_url: 'https://librarr.local/dl/601',
                },
              ],
            }),
            { status: 200, headers: { 'content-type': 'application/json' } },
          );
        }
        return null;
      });

      window.__remount('http://bookward.test/', { initialLibrarrConnected: 1 });
      const findBtn = document.querySelector('article[data-book-card="601"] button[data-card-action="librarr"]');
      findBtn.focus();
      findBtn.click();

      for (let i = 0; i < 40 && !document.querySelector('[data-librarr-retry]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
      const alertText = dialog?.querySelector('[role="alert"] span')?.textContent?.trim() ?? null;
      dialog?.querySelector('[data-librarr-retry]')?.focus();
      return {
        alertText,
        hasFailedToFetch: Boolean(document.body.textContent?.includes('Failed to fetch')),
      };
    })()`);
    expect(librarrFail1).toEqual({
      alertText: "Librarr search failed.",
      hasFailedToFetch: false,
    });

    // Press Enter on Retry -> check mid-flight focus stays inside dialog, then settles on remounted Retry button
    await session.pressKey("Enter");
    const librarrFail2 = await session.evaluate<{
      midFlightContainedInDialog: boolean;
      settledOnRetryButton: boolean;
      settledInsideDialog: boolean;
    }>(`(async () => {
      await new Promise((r) => setTimeout(r, 12));
      const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
      const midFlightContainedInDialog = Boolean(
        dialog &&
          document.activeElement &&
          document.activeElement !== document.body &&
          dialog.contains(document.activeElement),
      );
      for (let i = 0; i < 40 && !dialog?.querySelector('[data-librarr-retry]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 25));
      const retryBtn = dialog?.querySelector('[data-librarr-retry]');
      return {
        midFlightContainedInDialog,
        settledOnRetryButton: Boolean(retryBtn && document.activeElement === retryBtn),
        settledInsideDialog: Boolean(dialog && document.activeElement && dialog.contains(document.activeElement)),
      };
    })()`);
    expect(librarrFail2).toEqual({
      midFlightContainedInDialog: true,
      settledOnRetryButton: true,
      settledInsideDialog: true,
    });

    // Press Enter on Retry again -> recovers with result and focuses loaded result Add button inside dialog
    await session.pressKey("Enter");
    const librarrRecovered = await session.evaluate<{
      focusedResultAction: boolean;
      settledInsideDialog: boolean;
    }>(`(async () => {
      const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
      for (let i = 0; i < 40 && !dialog?.querySelector('[data-librarr-result-action]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 25));
      const resultBtn = dialog?.querySelector('[data-librarr-result-action]');
      return {
        focusedResultAction: Boolean(resultBtn && document.activeElement === resultBtn),
        settledInsideDialog: Boolean(dialog && document.activeElement && dialog.contains(document.activeElement)),
      };
    })()`);
    expect(librarrRecovered).toEqual({
      focusedResultAction: true,
      settledInsideDialog: true,
    });
  });

  it("shows InlineAlert with retry and recovers when RemoveReadModal chunk fails from Settings Recent reads", async () => {
    const outcome = await session.evaluate<{
      unhandled: string[];
      attemptsAfterFailure: number;
      alertText: string | null;
      focusedTriggerAfterFailure: string | null;
      attemptsAfterRetry: number;
      dialogOpenedAfterRetry: boolean;
      alertClearedAfterRetry: boolean;
      dialogTitle: string | null;
    }>(`(async () => {
      window.__resetTelemetry();
      window.__setCustomFetch(null);
      window.__remount('http://bookward.test/?view=settings', {
        starterDemoRead: true,
      });

      for (let i = 0; i < 40 && !document.querySelector('[data-remove-read-trigger="recent-11"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }

      window.__armChunkFailure('RemoveReadModal', { count: 1 });
      const trigger = document.querySelector('[data-remove-read-trigger="recent-11"]');
      trigger.focus();
      trigger.click();
      window.__flush();

      for (let i = 0; i < 40 && !document.querySelector('[data-remove-read-chunk-error] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 20));

      const alertText =
        document.querySelector('[data-remove-read-chunk-error] [role="alert"]')?.textContent?.trim() ??
        null;
      const focusedTriggerAfterFailure =
        document.activeElement?.getAttribute('data-remove-read-trigger') ?? null;
      const attemptsAfterFailure = window.__chunkAttempts.RemoveReadModal ?? 0;

      const retryBtn = document.querySelector('[data-remove-read-chunk-retry]');
      retryBtn.focus();
      retryBtn.click();
      window.__flush();

      for (let i = 0; i < 40 && !document.querySelector('dialog#remove-read-dialog[open]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 20));

      const dialog = document.querySelector('dialog#remove-read-dialog[open]');
      return {
        unhandled: [...window.__unhandledRejections],
        attemptsAfterFailure,
        alertText,
        focusedTriggerAfterFailure,
        attemptsAfterRetry: window.__chunkAttempts.RemoveReadModal ?? 0,
        dialogOpenedAfterRetry: Boolean(dialog && dialog.matches(':modal')),
        alertClearedAfterRetry: !document.querySelector('[data-remove-read-chunk-error]'),
        dialogTitle: dialog?.querySelector('#remove-read-title')?.textContent?.trim() ?? null,
      };
    })()`);

    expect(outcome).toEqual({
      unhandled: [],
      attemptsAfterFailure: 1,
      alertText: "Remove from read dialog could not be loaded.",
      focusedTriggerAfterFailure: "recent-11",
      attemptsAfterRetry: 2,
      dialogOpenedAfterRetry: true,
      alertClearedAfterRetry: true,
      dialogTitle: "Remove from read",
    });
  });

  it("preloads SourcesView for check_q/check_isbn without view=sources and SSR-renders prefilled Check a book results and errors", async () => {
    const deepLinkUrl = new URL("http://bookward.test/?check_q=Dune");
    mockPage.url = deepLinkUrl;
    mockPage.shallow = null;

    const resolvedWithResults = await runLoad(deepLinkUrl.href, {
      initialBookCheckSearch: {
        query: "Dune",
        results: [
          {
            title: "Dune",
            author: "Frank Herbert",
            description: "Desert planet classic.",
            cover_url: "",
            genres: ["Science Fiction"],
            release_date: "1965-08-01",
            publish_year: 1965,
            isbn13: "9780441172719",
            isbn10: "0441172717",
            provider: "openlibrary",
            provider_id: "OL893415W",
            library_status: null,
            library_rating: null,
            candidate_id: null,
          },
        ],
        attempted: true,
        error: null,
      },
    });
    expect(resolvedWithResults.initialSourcesView).toBe(SourcesView);
    expect(resolvedWithResults.initialSettingsView).toBeNull();

    const { body: resultsBody } = render(Page, {
      props: {
        data: resolvedWithResults as never,
        form: null,
      },
    });
    expect(resultsBody).toContain('id="sources-check-book-heading"');
    expect(resultsBody).toContain('value="Dune"');
    expect(resultsBody).toContain("Catalog matches (1)");
    expect(resultsBody).toContain("Frank Herbert");

    const invalidUrl = new URL("http://bookward.test/?check_isbn=9780441172710");
    mockPage.url = invalidUrl;
    const resolvedWithError = await runLoad(invalidUrl.href, {
      initialBookCheckSearch: {
        query: "9780441172710",
        results: [],
        attempted: false,
        error: "Enter a valid 10-digit or 13-digit ISBN with a valid checksum.",
      },
    });
    expect(resolvedWithError.initialSourcesView).toBe(SourcesView);

    const { body: errorBody } = render(Page, {
      props: {
        data: resolvedWithError as never,
        form: null,
      },
    });
    expect(errorBody).toContain('id="check-book-validation-guidance"');
    expect(errorBody).toContain(
      "Enter a valid 10-digit or 13-digit ISBN with a valid checksum.",
    );
    expect(errorBody).toContain('value="9780441172710"');
    expect(errorBody).not.toContain("No catalog matches found.");
  });

  it("SSR-renders the Quick-check bookmarklet card in SettingsView with a draggable javascript: link and copy button", async () => {
    const settingsUrl = new URL("https://bookward.example/?view=settings");
    mockPage.url = settingsUrl;
    mockPage.shallow = null;

    const resolved = await runLoad(settingsUrl.href);
    expect(resolved.initialSettingsView).toBe(SettingsView);

    const { body } = render(Page, {
      props: {
        data: resolved as never,
        form: null,
      },
    });
    expect(body).toContain('id="settings-bookmarklet"');
    expect(body).toContain("Quick-check bookmarklet");
    expect(body).toContain("Check in Bookward");
    expect(body).toContain("Copy bookmarklet URL");
    expect(body).toContain('draggable="true"');
    expect(body).toContain('href="javascript:(function(){');
    expect(body).toContain("https://bookward.example/?view=sources");
  });

  it("SSR-renders the OPDS 1.2 catalog URL alongside Atom feed URLs in SettingsView", async () => {
    const settingsUrl = new URL("https://bookward.example/?view=settings");
    mockPage.url = settingsUrl;
    mockPage.shallow = null;

    const resolved = await runLoad(settingsUrl.href);
    const { body: pageBody } = render(Page, {
      props: {
        data: resolved as never,
        form: null,
      },
    });
    expect(pageBody).toContain('id="settings-atom-feeds"');
    expect(pageBody).toContain("OPDS 1.2 e-reader apps");
    expect(pageBody).toContain('placeholder="Miniflux / NetNewsWire / KOReader"');

    const { body: revealedBody } = render(SettingsView as never, {
      props: {
        data: resolved as never,
        profile: resolved.profile as never,
        history: [],
        backupStatus: resolved.backupStatus as never,
        catalogQuality: resolved.catalogQuality as never,
        hasLoadedCatalogQuality: true,
        historyHydrated: true,
        activeView: "settings",
        sessionKey: {},
        readingHistoryCacheKey: {},
        profileHeaders: {},
        librarrUrl: "",
        librarrConnected: false,
        configuredLibrarrMediaType: "ebook",
        optimisticLibrarr: () => undefined,
        revealedApiToken: null,
        revealedFeedToken: "bkf_opds_test_token",
        setPending: () => () => undefined,
        isPending: () => false,
        go: () => undefined,
        announceActionSuccess: () => undefined,
        announceActionError: () => undefined,
        onCatalogAuditCompleted: () => undefined,
        motionDuration: () => 0,
        motionDelay: () => 0,
      } as never,
    });
    expect(revealedBody).toContain("OPDS 1.2 catalog");
    expect(revealedBody).toContain("https://bookward.example/feeds/bkf_opds_test_token/opds");
    expect(revealedBody).toContain('aria-label="Copy OPDS 1.2 catalog URL"');
    expect(revealedBody).toContain(
      "https://bookward.example/feeds/bkf_opds_test_token/discover.atom",
    );
    expect(revealedBody).toContain(
      "https://bookward.example/feeds/bkf_opds_test_token/shortlist.atom",
    );
  });

  it("SSR-renders an inline alert in SettingsView when librarr_delivery_last_status is failed", async () => {
    const settingsUrl = new URL("https://bookward.example/?view=settings");
    mockPage.url = settingsUrl;
    mockPage.shallow = null;

    const resolved = await runLoad(settingsUrl.href);
    const { body } = render(SettingsView as never, {
      props: {
        data: resolved as never,
        profile: {
          ...(resolved.profile as Record<string, unknown>),
          librarr_url: "http://librarr:5050",
          librarr_api_key_set: true,
          librarr_delivery_last_status: "failed",
          librarr_delivery_last_attempt_at: "2026-12-27T12:00:00+00:00",
          librarr_delivery_last_error: "HTTP 401 Unauthorized",
          librarr_delivery_failure_count: 2,
          librarr_delivery_next_retry_at: "2026-12-27T12:20:00+00:00",
        } as never,
        history: [],
        backupStatus: resolved.backupStatus as never,
        catalogQuality: resolved.catalogQuality as never,
        hasLoadedCatalogQuality: true,
        historyHydrated: true,
        activeView: "settings",
        sessionKey: {},
        readingHistoryCacheKey: {},
        profileHeaders: {},
        librarrUrl: "http://librarr:5050",
        librarrConnected: true,
        configuredLibrarrMediaType: "audiobook",
        optimisticLibrarr: () => undefined,
        revealedApiToken: null,
        setPending: () => () => undefined,
        isPending: () => false,
        go: () => undefined,
        announceActionSuccess: () => undefined,
        announceActionError: () => undefined,
        onCatalogAuditCompleted: () => undefined,
        motionDuration: () => 0,
        motionDelay: () => 0,
      } as never,
    });
    expect(body).toContain('role="alert"');
    expect(body).toContain("Librarr delivery check failed");
    expect(body).toContain("2026-12-27T12:00:00+00:00");
    expect(body).toContain("HTTP 401 Unauthorized");
    expect(body).toContain("2026-12-27T12:20:00+00:00");
  });

  it("SSR-renders an inline alert in SettingsView when embedding_last_status is failed and hides it when cleared", async () => {
    const settingsUrl = new URL("https://bookward.example/?view=settings");
    mockPage.url = settingsUrl;
    mockPage.shallow = null;

    const resolved = await runLoad(settingsUrl.href);
    const baseProps = {
      data: resolved as never,
      history: [],
      backupStatus: resolved.backupStatus as never,
      catalogQuality: resolved.catalogQuality as never,
      hasLoadedCatalogQuality: true,
      historyHydrated: true,
      activeView: "settings",
      sessionKey: {},
      readingHistoryCacheKey: {},
      profileHeaders: {},
      librarrUrl: "",
      librarrConnected: false,
      configuredLibrarrMediaType: "audiobook",
      optimisticLibrarr: () => undefined,
      revealedApiToken: null,
      setPending: () => () => undefined,
      isPending: () => false,
      go: () => undefined,
      announceActionSuccess: () => undefined,
      announceActionError: () => undefined,
      onCatalogAuditCompleted: () => undefined,
      motionDuration: () => 0,
      motionDelay: () => 0,
    };

    const { body } = render(SettingsView as never, {
      props: {
        ...baseProps,
        profile: {
          ...(resolved.profile as Record<string, unknown>),
          embedding_backend: "ollama",
          embedding_model: "qwen3-embedding:0.6b",
          embedding_url: "http://ollama:11434",
          embedding_last_status: "failed",
          embedding_last_attempt_at: "2026-12-29T11:42:10+00:00",
          embedding_last_error:
            "Could not connect to http://ollama:11434 (All connection attempts failed).",
          embedding_failure_count: 1,
          embedding_next_retry_at: "2026-12-29T11:52:10+00:00",
          embedding_last_failed_job_kind: "score",
        } as never,
      } as never,
    });
    expect(body).toContain('role="alert"');
    expect(body).toContain("Embedding scoring failed");
    expect(body).toContain(
      'on <time datetime="2026-12-29T11:42:10+00:00">2026-12-29T11:42:10+00:00</time> UTC',
    );
    expect(body).toContain(
      "Could not connect to http://ollama:11434 (All connection attempts failed).",
    );
    expect(body).toContain(
      'Next automatic retry at <time datetime="2026-12-29T11:52:10+00:00">2026-12-29T11:52:10+00:00</time> UTC.',
    );
    expect(body).toContain('action="?/rebuildEmbeddings"');
    expect(body).toContain("Retry now");

    const { body: clearedBody } = render(SettingsView as never, {
      props: {
        ...baseProps,
        profile: {
          ...(resolved.profile as Record<string, unknown>),
          embedding_backend: "local",
          embedding_model: "hashing-768",
          embedding_url: "",
          embedding_last_status: "",
          embedding_last_attempt_at: "",
          embedding_last_error: "",
          embedding_failure_count: 0,
          embedding_next_retry_at: "",
          embedding_last_failed_job_kind: "",
        } as never,
      } as never,
    });
    expect(clearedBody).not.toContain("Embedding scoring failed");
    expect(clearedBody).not.toContain("Embedding rebuild failed");
    expect(clearedBody).not.toContain("Retry now");
  });
});
