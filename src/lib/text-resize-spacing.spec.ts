import type { ChildProcess } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import http from "node:http";
import { dirname, join, resolve } from "node:path";
import type { Readable, Writable } from "node:stream";
import { fileURLToPath } from "node:url";
import { compile } from "@tailwindcss/node";
import tailwindcss from "@tailwindcss/vite";
import { render } from "svelte/server";
import { build, type Plugin } from "vite";
import { describe, expect, it } from "vitest";
import { createTestBuildPlugins } from "./components/svelte-dom-test-harness";
import ThemePicker from "./components/ThemePicker.svelte";
import { resolveChromeBinary, spawnIsolatedChrome } from "./test-chrome";

const LIB_DIR = dirname(fileURLToPath(import.meta.url));
const PROJECT_ROOT = resolve(LIB_DIR, "../..");
const ROUTES_DIR = join(LIB_DIR, "../routes");

function readSource(relativePath: string): string {
  return readFileSync(fileURLToPath(new URL(relativePath, import.meta.url)), "utf8");
}

class CdpClient {
  private nextId = 1;
  private sessionId = "";
  private closed = false;
  private pending = new Map<
    number,
    { resolve: (value: unknown) => void; reject: (err: Error) => void }
  >();
  private terminalError: Error | null = null;

  constructor(
    private readonly proc: ChildProcess,
    private readonly pipeWrite: Writable,
    pipeRead: Readable,
  ) {
    pipeWrite.on("error", () => {});
    pipeRead.on("error", () => {});

    let buffer = "";
    pipeRead.setEncoding("utf8");
    pipeRead.on("data", (chunk: string) => {
      buffer += chunk;
      let nullIdx = buffer.indexOf("\0");
      while (nullIdx !== -1) {
        const raw = buffer.slice(0, nullIdx);
        buffer = buffer.slice(nullIdx + 1);
        if (raw.trim()) {
          const payload = JSON.parse(raw) as {
            id?: number;
            result?: unknown;
            error?: unknown;
          };
          if (typeof payload.id === "number") {
            const waiter = this.pending.get(payload.id);
            if (waiter) {
              this.pending.delete(payload.id);
              if (payload.error) {
                waiter.reject(new Error(JSON.stringify(payload.error)));
              } else {
                waiter.resolve(payload.result ?? {});
              }
            }
          }
        }
        nullIdx = buffer.indexOf("\0");
      }
    });
    proc.on("error", (err) => {
      if (this.closed) return;
      this.failPending(new Error(`Chrome process error: ${err.message}`));
    });
    proc.on("exit", () => {
      if (this.closed) return;
      this.failPending(new Error("Chrome process exited unexpectedly"));
    });
  }

  failPending(err: Error): void {
    this.terminalError ??= err;
    for (const waiter of this.pending.values()) {
      waiter.reject(this.terminalError);
    }
    this.pending.clear();
  }

  async initPageSession(): Promise<void> {
    const created = await this.send<{ targetId: string }>(
      "Target.createTarget",
      { url: "about:blank" },
      false,
    );
    const attached = await this.send<{ sessionId: string }>(
      "Target.attachToTarget",
      { targetId: created.targetId, flatten: true },
      false,
    );
    this.sessionId = String(attached.sessionId);
    await this.send("Page.enable");
    await this.send("Runtime.enable");
  }

  send<T = Record<string, unknown>>(
    method: string,
    params: Record<string, unknown> = {},
    useSession = true,
  ): Promise<T> {
    if (
      this.terminalError ||
      this.proc.exitCode !== null ||
      this.proc.signalCode !== null
    ) {
      return Promise.reject(
        this.terminalError ?? new Error("Chrome process exited unexpectedly"),
      );
    }
    const id = this.nextId++;
    const payload: Record<string, unknown> = { id, method, params };
    if (useSession && this.sessionId) {
      payload.sessionId = this.sessionId;
    }
    return new Promise<T>((resolveSend, rejectSend) => {
      this.pending.set(id, {
        resolve: resolveSend as (value: unknown) => void,
        reject: rejectSend,
      });
      this.pipeWrite.write(`${JSON.stringify(payload)}\0`, (err) => {
        if (err) {
          const waiter = this.pending.get(id);
          if (waiter) {
            this.pending.delete(id);
            waiter.reject(
              this.terminalError ??
                new Error(`Chrome process exited unexpectedly (${err.message})`),
            );
          }
        }
      });
    });
  }

  async eval<T>(expression: string): Promise<T> {
    const response = await this.send<{
      result?: { value?: T };
      exceptionDetails?: unknown;
    }>("Runtime.evaluate", {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (response.exceptionDetails) {
      throw new Error(`CDP eval error: ${JSON.stringify(response.exceptionDetails)}`);
    }
    return response.result?.value as T;
  }

  close(): void {
    this.closed = true;
    this.failPending(new Error("CDP client closed"));
  }
}

type HarnessAssets = {
  files: Map<string, { body: string | Uint8Array; contentType: string }>;
};

let cachedHarnessPromise: Promise<HarnessAssets> | null = null;

function buildRealComponentHarness(): Promise<HarnessAssets> {
  if (!cachedHarnessPromise) {
    cachedHarnessPromise = buildRealComponentHarnessUncached();
  }
  return cachedHarnessPromise;
}

async function buildRealComponentHarnessUncached(): Promise<HarnessAssets> {
  const virtualEntryId = "\0virtual:reflow-harness-entry.ts";
  const virtualPageStateId = "\0virtual:kit-app-state.svelte.js";
  const virtualFormsId = "\0virtual:kit-app-forms.js";
  const virtualNavId = "\0virtual:kit-app-navigation.js";

  const virtualKitPlugin: Plugin = {
    name: "virtual-reflow-kit-shims",
    resolveId(id) {
      if (id === "virtual:reflow-harness-entry.ts") return virtualEntryId;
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
            url: new URL(typeof window !== 'undefined' ? window.location.href : 'http://127.0.0.1/'),
            params: {},
            route: { id: '/' },
            status: 404,
            error: { message: 'Page not found' },
            data: {},
            form: null,
            state: {},
          });
          export const liveHomeProps = $state({ data: {}, form: null });
          export function setHarnessPage(patch) {
            if (patch.href) page.url = new URL(patch.href, window.location.origin);
            if (typeof patch.status === 'number') page.status = patch.status;
            if ('error' in patch) page.error = patch.error;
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
          function enhanceForm(formElement, submit) {
            const onSubmit = (event) => {
              event.preventDefault();
              if (typeof submit === 'function') {
                let cancelled = false;
                const handleResult = submit({
                  action: new URL(formElement.action || window.location.href),
                  formData: new FormData(formElement),
                  formElement,
                  controller: new AbortController(),
                  submitter: event.submitter ?? null,
                  cancel: () => {
                    cancelled = true;
                  },
                });
                if (!cancelled && typeof handleResult === 'function') {
                  window.__lastEnhanceResultHandler = handleResult;
                }
              }
            };
            formElement.addEventListener('submit', onSubmit);
            return {
              destroy() {
                formElement.removeEventListener('submit', onSubmit);
              },
            };
          }
          export async function applyAction() {}
          export function deserialize(result) {
            return JSON.parse(result);
          }
        `;
      }
      if (id === virtualNavId) {
        return `
          import { setHarnessPage } from '$app/state';
          export async function goto(url, opts = {}) {
            const resolved = new URL(url, window.location.href);
            const state = opts?.state ?? {};
            if (opts?.replace) {
              window.history.replaceState(state, '', resolved);
            } else {
              window.history.pushState(state, '', resolved);
            }
            setHarnessPage({ href: resolved.href });
          }
          export async function refreshAll() {}
        `;
      }
      if (id === virtualEntryId) {
        return `
          import { flushSync, mount, unmount } from 'svelte';
          import { liveHomeProps, setHarnessPage } from '$app/state';
          import '${join(ROUTES_DIR, "layout.css")}';
          import HomePage from '${join(ROUTES_DIR, "+page.svelte")}';
          import LoginPage from '${join(ROUTES_DIR, "login/+page.svelte")}';
          import AccountPage from '${join(ROUTES_DIR, "account/+page.svelte")}';
          import AdminPage from '${join(ROUTES_DIR, "admin/+page.svelte")}';
          import ErrorPage from '${join(ROUTES_DIR, "+error.svelte")}';

          const routes = {
            home: HomePage,
            login: LoginPage,
            account: AccountPage,
            admin: AdminPage,
            error: ErrorPage,
          };

          let currentInstance = null;

          window.__harness = {
            mountRoute(routeName, props = {}, pagePatch = {}) {
              const target = document.getElementById('app');
              if (currentInstance) {
                unmount(currentInstance);
                currentInstance = null;
              }
              target.innerHTML = '';
              setHarnessPage({
                href: pagePatch.href ?? 'http://127.0.0.1/',
                status: pagePatch.status ?? 404,
                error: pagePatch.error ?? { message: 'Not found' },
              });
              const Component = routes[routeName];
              flushSync(() => {
                if (routeName === 'home') {
                  liveHomeProps.data = props.data;
                  liveHomeProps.form = props.form ?? null;
                  currentInstance = mount(Component, {
                    target,
                    props: {
                      get data() {
                        return liveHomeProps.data;
                      },
                      get form() {
                        return liveHomeProps.form;
                      },
                    },
                  });
                } else {
                  currentInstance = mount(Component, { target, props });
                }
              });
              return true;
            },
            setForm(nextForm) {
              flushSync(() => {
                liveHomeProps.form = nextForm;
              });
            },
            setPage(patch) {
              flushSync(() => {
                setHarnessPage(patch);
              });
            },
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
        input: "virtual:reflow-harness-entry.ts",
        output: {
          entryFileNames: "assets/entry.js",
          chunkFileNames: "assets/[name]-[hash].js",
          assetFileNames: "assets/[name][extname]",
        },
      },
    },
  });

  const outputs = Array.isArray(result) ? result : [result];
  const files = new Map<string, { body: string | Uint8Array; contentType: string }>();
  const cssLinks: string[] = [];

  for (const bundle of outputs) {
    if (!("output" in bundle)) continue;
    for (const item of bundle.output) {
      const urlPath = `/${item.fileName}`;
      if (item.type === "chunk") {
        files.set(urlPath, {
          body: item.code,
          contentType: "text/javascript; charset=utf-8",
        });
      } else {
        const contentType = item.fileName.endsWith(".css")
          ? "text/css; charset=utf-8"
          : item.fileName.endsWith(".svg")
            ? "image/svg+xml"
            : "application/octet-stream";
        files.set(urlPath, {
          body: item.source,
          contentType,
        });
        if (item.fileName.endsWith(".css")) {
          cssLinks.push(`<link rel="stylesheet" href="${urlPath}" />`);
        }
      }
    }
  }

  const indexHtml = `<!doctype html>
<html lang="en" data-theme="cerberus" data-mode="dark" data-color-scheme="dark" class="dark">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <meta name="theme-color" content="#121212" />
  ${cssLinks.join("\n  ")}
  <style id="mode-override"></style>
</head>
<body class="m-0 bg-surface-50-950 text-surface-900-100">
  <div id="cascade-probe" hidden>
    <button id="plain-utility-btn" class="btn h-10 text-left whitespace-nowrap">Plain utility button</button>
    <button id="reflow-btn" class="btn btn-reflow w-36">Save Librarr connection settings</button>
    <button id="reflow-overridden-btn" class="btn btn-reflow h-12 text-left whitespace-nowrap">Utility wins over layer</button>
    <code id="inline-code-probe">afterword_engine.auth_admin release-hold auth --confirm</code>
    <code id="nowrap-code-probe" class="code-reflow whitespace-nowrap">no wrap</code>
    <pre id="pre-code-wrapper"><code id="pre-code-probe">line 1
  line 2</code></pre>
  </div>
  <div id="app"></div>
  <script type="module" src="/assets/entry.js"></script>
</body>
</html>`;

  files.set("/", {
    body: indexHtml,
    contentType: "text/html; charset=utf-8",
  });

  return { files };
}

async function withHarnessServer<T>(
  assets: HarnessAssets,
  fn: (baseUrl: string) => Promise<T>,
): Promise<T> {
  const librarrResultsPayload = {
    results: Array.from({ length: 8 }, (_, idx) => ({
      id: `lib-${idx + 1}`,
      title: `The Ministry for the Future: Unabridged Annotated Edition Volume ${idx + 1}`,
      author: "Kim Stanley Robinson · Narrated by Jennifer Vuletic and Full Ensemble Cast",
      format: "audiobook",
      score: idx < 2 ? 95 - idx : 82 - idx,
      cover_url: "",
    })),
  };

  const server = http.createServer((req, res) => {
    const reqUrl = new URL(req.url ?? "/", "http://127.0.0.1");
    if (reqUrl.pathname === "/api/librarr/search/stream") {
      if ((reqUrl.searchParams.get("q") ?? "").includes("gateway-error-320x256")) {
        res.writeHead(502, { "content-type": "application/json; charset=utf-8" });
        res.end(
          JSON.stringify({
            detail:
              "Librarr gateway request failed for https://librarr-internal-gateway.cluster.example.org/api/v1/search/audiobooks/extremely-long-unbroken-diagnostic-endpoint-path-segment-320x256",
          }),
        );
        return;
      }
      res.writeHead(200, { "content-type": "text/event-stream; charset=utf-8" });
      res.end(
        `event: results\ndata: ${JSON.stringify(librarrResultsPayload)}\n\nevent: complete\ndata: {}\n\n`,
      );
      return;
    }
    if (reqUrl.pathname === "/api/books/read" || reqUrl.pathname === "/api/reading-history") {
      res.writeHead(200, { "content-type": "application/json; charset=utf-8" });
      res.end(
        JSON.stringify({
          items: Array.from({ length: 35 }, (_, idx) => ({
            id: idx + 1,
            title: `Ancillary Justice Collector Archive Volume ${idx + 1}`,
            author: "Ann Leckie",
            rating: (idx % 5) + 1,
            read_at: "2026-02-14",
            source: "goodreads_csv",
            created_at: "2026-02-15T00:00:00Z",
            rank_score: 88.5,
            algorithm_score: null,
            algorithm_explanation: [],
            metadata_confidence: 0.92,
          })),
        }),
      );
      return;
    }
    if (
      reqUrl.pathname === "/api/books/read/scores" ||
      reqUrl.pathname === "/api/reading-history/scores"
    ) {
      res.writeHead(503, { "content-type": "application/json; charset=utf-8" });
      res.end(JSON.stringify({ detail: "Temporary score service interruption." }));
      return;
    }
    if (reqUrl.pathname === "/api/backups") {
      setTimeout(() => {
        res.writeHead(200, { "content-type": "application/json; charset=utf-8" });
        res.end(
          JSON.stringify({
            enabled: true,
            interval_hours: 24,
            retention_count: 7,
            last_success_at: "2026-11-24T02:00:00Z",
            last_error: null,
            next_backup_at: "2026-11-25T02:00:00Z",
            database_size_bytes: 524288,
            live_size_bytes: 524288,
            reclaimable_bytes: 0,
            auto_vacuum_mode: "incremental",
            backup_total_size_bytes: 524288,
            evidence_used_bytes: 65536,
            evidence_quota_bytes: 536870912,
            evidence_status: "ok",
            evidence_rotation_enabled: true,
            retention_enabled: true,
            backups: [
              {
                id: "bookward-20261124T020000Z-a1b2c3d4",
                created_at: "2026-11-24T02:00:00Z",
                size_bytes: 524288,
              },
            ],
          }),
        );
      }, 35);
      return;
    }
    if (reqUrl.pathname.startsWith("/api/telemetry")) {
      res.writeHead(204);
      res.end();
      return;
    }
    const asset = assets.files.get(reqUrl.pathname);
    if (!asset) {
      res.writeHead(404);
      res.end("Not found");
      return;
    }
    res.writeHead(200, { "content-type": asset.contentType });
    res.end(asset.body);
  });

  const port = await new Promise<number>((resolveListen, rejectListen) => {
    server.listen(0, "127.0.0.1", () => {
      const addr = server.address();
      resolveListen(typeof addr === "object" && addr ? addr.port : 0);
    });
    server.on("error", rejectListen);
  });

  try {
    return await fn(`http://127.0.0.1:${port}`);
  } finally {
    await new Promise<void>((resolveClose) => server.close(() => resolveClose()));
  }
}

async function withHeadlessChrome<T>(
  binary: string,
  fn: (cdp: CdpClient) => Promise<T>,
  options: { disableSmoothScrolling?: boolean } = {},
): Promise<T> {
  const { proc, close } = spawnIsolatedChrome({
    binary,
    profilePrefix: "bookward-reflow-spec-",
    args: [
      "--headless",
      "--disable-background-networking",
      ...(options.disableSmoothScrolling === false ? [] : ["--disable-smooth-scrolling"]),
      "--remote-debugging-pipe",
      "about:blank",
    ],
    stdio: ["ignore", "ignore", "pipe", "pipe", "pipe"],
  });

  const pipeWrite = proc.stdio[3] as Writable;
  const pipeRead = proc.stdio[4] as Readable;
  const cdp = new CdpClient(proc, pipeWrite, pipeRead);

  try {
    await cdp.initPageSession();
    return await fn(cdp);
  } finally {
    cdp.close();
    await close();
  }
}

function createHomeFixtureData() {
  const discoverBook = {
    id: 101,
    title: "The Long Way to a Small, Angry Planet (Wayfarers Special Archive Edition)",
    author: "Becky Chambers",
    synopsis: "A crew tunnels wormholes across deep space.",
    cover_url: "",
    source_url: "https://books.example.org/wayfarers/small-angry-planet",
    published_on: "2026-03-01",
    published_kind: "published",
    genres: ["Science Fiction", "Space Opera"],
    score: 94,
    metadata_confidence: 0.95,
    reason: "Matches your high ratings for character-driven speculative fiction.",
    status: "recommended",
    source_name: "Locus Recommended Reading",
    recommendation_run_id: "run-1",
  };
  const savedBook = {
    ...discoverBook,
    id: 102,
    title: "A Memory Called Empire (Teixcalaan Annotated Collector Volume)",
    author: "Arkady Martine",
    status: "saved",
  };
  const decisionBook = {
    ...discoverBook,
    id: 103,
    title: "The City We Became",
    author: "N. K. Jemisin",
    status: "maybe_later",
  };

  return {
    user: {
      id: "u-1",
      username: "alexandra-montgomery-archivist",
      display_name: "Alexandra Montgomery-Archivist",
      role: "admin",
      profile_id: "p-1",
    },
    recommendation_run_id: "run-1",
    books: [discoverBook, savedBook],
    recommendations_has_more: true,
    recommendation_genres: ["Science Fiction", "Space Opera"],
    decisions: [decisionBook],
    decisions_has_more: true,
    decision_genres: ["Science Fiction"],
    history: [
      {
        id: 1,
        title: "Piranesi",
        author: "Susanna Clarke",
        rating: 5,
        read_at: "2026-01-10",
      },
    ],
    readCount: 35,
    backupStatus: {
      enabled: true,
      interval_hours: 24,
      retention_count: 7,
      last_success_at: "2026-11-24T02:00:00Z",
      last_error: null,
      next_backup_at: "2026-11-25T02:00:00Z",
      backups: [
        {
          id: "bookward-20261124T020000Z-a1b2c3d4",
          created_at: "2026-11-24T02:00:00Z",
          size_bytes: 524288,
        },
      ],
    },
    digestReview: {
      requested: true,
      ids: [101],
      books: [discoverBook],
    },
    sources: [
      {
        id: 501,
        name: "Tor Speculative Releases Feed",
        label: "Tor Speculative Releases Feed",
        url: "https://books.example.org/feeds/extremely-long-unbroken-catalog-identifier-segment-2026/rss.xml",
        enabled: 1,
        kind: "rss",
        is_default: 0,
        lifecycle: "permanent" as const,
        filters: { include_genres: ["science fiction"], exclude_genres: [] },
        last_status: "ok",
        last_scanned_at: "2026-11-24T01:00:00Z",
      },
    ],
    profile: {
      goodreads_url: "https://www.goodreads.com/review/list_rss/12345678?shelf=read",
      goodreads_rss_last_sync_at: "2026-11-24T02:00:00Z",
      goodreads_rss_last_status: "ok",
      goodreads_rss_last_attempt_at: "2026-11-24T02:00:00Z",
      goodreads_rss_last_error: "",
      default_source_enabled: 1,
      librar_url: "https://librarr.example.org",
      librar_connected: 1,
      embedding_backend: "openai",
      embedding_model: "text-embedding-3-small",
      embedding_url: "https://api.openai.example.org/v1",
      embedding_api_key_set: true,
      librarr_url: "https://librarr.example.org",
      librarr_api_key_set: true,
      nyt_api_key_set: true,
      google_books_api_key_set: true,
      librarr_media_type: "audiobook" as const,
      source_sync_interval_hours: 24,
      llm_rerank: {
        enabled: true,
        provider: "openai_compatible",
        api_url: "https://llm.example.org/v1",
        model: "gpt-4o-mini",
        api_key_set: true,
      },
      digest: {
        enabled: true,
        channels: ["discord", "email"] as Array<"discord" | "email">,
        day: 1,
        time: "08:00",
        timezone: "America/Phoenix",
        minimum_score: 75,
        maximum_books: 5,
        only_new: true,
        app_url: "https://bookward.example.org",
        discord_webhook_set: true,
        email_to: "reader@example.org",
        email_from: "bookward@example.org",
        smtp_host: "smtp.example.org",
        smtp_port: 587,
        smtp_security: "starttls" as const,
        smtp_username_set: true,
        smtp_password_set: true,
        last_delivery: {
          id: 9,
          channel: "email",
          status: "failed",
          sent_at: null,
          updated_at: "2026-11-24T08:00:00Z",
          error: "SMTP connection timed out.",
        },
      },
      api_tokens: [
        {
          id: 71,
          name: "Home Assistant Reading Automation Token",
          token_prefix: "bkw_live_98ab",
          created_at: "2026-11-01",
          last_used_at: "2026-11-23",
          revoked_at: null,
        },
      ],
    },
  };
}

describe("WCAG 1.4.4 resize text and 1.4.12 text spacing reflow", () => {
  it("compiles layout.css reflow helpers in CSS cascade layers without global .btn or .badge overrides", async () => {
    const layoutCss = readSource("../routes/layout.css");
    const compiler = await compile(layoutCss, {
      base: ROUTES_DIR,
      onDependency: () => {},
    });

    const compiledCss = compiler.build([
      "header-reflow",
      "text-reflow",
      "url-reflow",
      "code-reflow",
      "btn-reflow",
      "btn",
      "badge",
      "h-12",
      "text-left",
      "whitespace-nowrap",
    ]);

    expect(compiledCss).toMatch(/@layer\s+[^;]*components\s*,\s*utilities\s*;/);
    expect(compiledCss).toContain("@layer components");
    expect(compiledCss).toMatch(
      /@layer components\s*\{[\s\S]*?:where\(code\):not\(pre code\)[\s\S]*?\.code-reflow\s*\{/,
    );
    // Only #274's narrow <= 24rem media block may target .btn:not(.btn-icon); no viewport-wide .btn or .badge overrides
    const withoutNarrowBtnMedia = compiledCss.replace(
      /@media\s*\(max-width:\s*24rem\)\s*\{[\s\S]*?\n\}/g,
      "",
    );
    expect(withoutNarrowBtnMedia).not.toContain(".btn:not(.btn-icon)");
    expect(compiledCss).not.toContain(".badge:not(");

    const btnIdx = compiledCss.indexOf(".btn {");
    const btnReflowIdx = compiledCss.indexOf(".btn-reflow {");
    const whitespaceNowrapIdx = compiledCss.indexOf(".whitespace-nowrap {");
    expect(btnIdx).toBeGreaterThan(-1);
    expect(btnReflowIdx).toBeGreaterThan(btnIdx);
    expect(whitespaceNowrapIdx).toBeGreaterThan(btnReflowIdx);
  });

  it("renders ThemePicker SSR triggers with PopoverDialog topLayer semantics and single-scroller structure", () => {
    const compactRender = render(ThemePicker, { props: { compact: true } });
    expect(compactRender.body).toContain('aria-label="Choose appearance"');
    expect(compactRender.body).toMatch(/aria-controls="[^"]+"/);
    expect(compactRender.body).toContain('aria-haspopup="dialog"');
    expect(compactRender.body).toContain("fixed right-4 top-4 left-auto bottom-auto z-[55]");
    expect(compactRender.body).toContain("sm:top-20");
    expect(compactRender.body).toContain("btn-reflow");
    expect(compactRender.body).toContain(">Appearance</span>");
    expect(compactRender.body).toContain("overflow-y-auto");
    expect(compactRender.body).not.toContain("max-h-[min(22rem,45vh)]");

    const standaloneRender = render(ThemePicker, { props: { compact: false } });
    expect(standaloneRender.body).toContain("btn-icon");
    expect(standaloneRender.body).toContain("absolute right-0 top-[calc(100%+0.75rem)] z-50");
    expect(standaloneRender.body).not.toContain(">Appearance</span>");
    expect(standaloneRender.body).not.toContain("max-h-[min(22rem,45vh)]");
  });

  it(
    "mounts the real Svelte route and ModalDialog/PopoverDialog components in Chromium to verify compact ThemePicker anchoring, 320px sticky nav flow, single-scroll ModalDialog trapping, and .btn reflow across routes",
    async () => {
      const chromeBinary = resolveChromeBinary();
      const assets = await buildRealComponentHarness();
      const homeData = createHomeFixtureData();
      const homeForm = {
        zeroMatchConfirm: {
          id: 501,
          url: "https://books.example.org/feeds/rss.xml",
          rawCount: 14,
          includeGenres: "cyberpunk",
          excludeGenres: "",
        },
      };

      await withHarnessServer(assets, async (baseUrl) => {
        await withHeadlessChrome(chromeBinary, async (cdp) => {
          await cdp.send("Emulation.setDeviceMetricsOverride", {
            width: 1280,
            height: 800,
            deviceScaleFactor: 2,
            mobile: false,
          });
          await cdp.send("Page.navigate", { url: baseUrl });

          // Wait for the real Vite client bundle to register window.__harness
          for (let attempt = 0; attempt < 300; attempt++) {
            const ready = await cdp.eval<boolean>(
              "typeof window.__harness?.mountRoute === 'function'",
            );
            if (ready) break;
            await new Promise((r) => setTimeout(r, 50));
          }

          // 1. Verify Tailwind utility cascade wins on plain .btn AND .btn-reflow above 24rem, and inline code wraps while <pre><code> preserves pre
          const cascadeMetrics = await cdp.eval<{
            plainHeight: string;
            plainAlign: string;
            plainWrap: string;
            reflowWraps: boolean;
            overrideHeight: string;
            overrideAlign: string;
            overrideWrap: string;
            inlineCodeWrap: string;
            nowrapCodeWrap: string;
            preCodeWrap: string;
          }>(`(() => {
            const probe = document.getElementById('cascade-probe');
            probe.hidden = false;
            const plain = getComputedStyle(document.getElementById('plain-utility-btn'));
            const reflowEl = document.getElementById('reflow-btn');
            const overridden = getComputedStyle(document.getElementById('reflow-overridden-btn'));
            const inlineCode = getComputedStyle(document.getElementById('inline-code-probe'));
            const nowrapCode = getComputedStyle(document.getElementById('nowrap-code-probe'));
            const preCode = getComputedStyle(document.getElementById('pre-code-probe'));
            const out = {
              plainHeight: plain.height,
              plainAlign: plain.textAlign,
              plainWrap: plain.whiteSpace,
              reflowWraps: reflowEl.scrollWidth <= reflowEl.clientWidth + 1 && reflowEl.clientHeight > 40,
              overrideHeight: overridden.height,
              overrideAlign: overridden.textAlign,
              overrideWrap: overridden.whiteSpace,
              inlineCodeWrap: inlineCode.whiteSpace,
              nowrapCodeWrap: nowrapCode.whiteSpace,
              preCodeWrap: preCode.whiteSpace,
            };
            probe.hidden = true;
            return out;
          })()`);
          expect(cascadeMetrics).toEqual({
            plainHeight: "40px",
            plainAlign: "left",
            plainWrap: "nowrap",
            reflowWraps: true,
            overrideHeight: "48px",
            overrideAlign: "left",
            overrideWrap: "nowrap",
            inlineCodeWrap: "normal",
            nowrapCodeWrap: "nowrap",
            preCodeWrap: "pre",
          });

          await cdp.send("Emulation.setDeviceMetricsOverride", {
            width: 375,
            height: 812,
            deviceScaleFactor: 2,
            mobile: false,
          });

          // Mount the REAL +page.svelte component!
          await cdp.eval(
            `window.__harness.mountRoute('home', { data: ${JSON.stringify(homeData)}, form: ${JSON.stringify(homeForm)} }, { href: '${baseUrl}/?digest=1' })`,
          );

          // 2. Open the REAL PopoverDialog profile menu and REAL compact ThemePicker at 375x812 (100% and 200%)
          await cdp.eval(`(() => {
            document.querySelector('button[aria-label="Open profile menu"]').click();
            document.querySelector('#profile-menu-panel button[aria-label="Choose appearance"]').click();
          })()`);

          // Wait for PopoverDialog's 180ms open tween (translateY(-8px) -> 0) to settle before measuring rects.
          for (let attempt = 0; attempt < 40; attempt++) {
            const settled = await cdp.eval<boolean>(`(() => {
              const trigger = document.querySelector('#profile-menu-panel button[aria-label="Choose appearance"]');
              const panelId = trigger?.getAttribute('aria-controls');
              const panel = panelId ? document.getElementById(panelId) : null;
              return Boolean(panel && !panel.hidden && !panel.style.transform);
            })()`);
            if (settled) break;
            await new Promise((r) => setTimeout(r, 25));
          }

          for (const cssMode of ["", "html { font-size: 200% !important; }"]) {
            await cdp.eval(
              `document.getElementById('mode-override').textContent = ${JSON.stringify(cssMode)}`,
            );
            // Wait for any CSS transitions on header controls (triggered when rem doubles at 200%)
            // to finish and for ResizeObserver / resize sync to settle before measuring rects.
            await cdp.eval(`(async () => {
              const header = document.querySelector('header');
              let lastBottom = header?.getBoundingClientRect().bottom ?? 0;
              const finiteAnimations = (header?.getAnimations?.({ subtree: true }) ?? []).filter((animation) => {
                const timing = animation.effect?.getComputedTiming?.();
                return Boolean(timing && Number.isFinite(timing.endTime));
              });
              if (finiteAnimations.length > 0) {
                await Promise.allSettled(finiteAnimations.map((animation) => animation.finished));
              }
              let stableFrames = 0;
              for (let frame = 0; frame < 60 && stableFrames < 2; frame++) {
                await new Promise((resolve) => requestAnimationFrame(resolve));
                const nextBottom = header?.getBoundingClientRect().bottom ?? 0;
                if (Math.abs(nextBottom - lastBottom) < 0.5) {
                  stableFrames += 1;
                } else {
                  stableFrames = 0;
                  lastBottom = nextBottom;
                }
              }
              window.dispatchEvent(new Event('resize'));
              await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
            })()`);

            const pickerMetrics = await cdp.eval<{
              isOpen: boolean;
              clearsHeader: boolean;
              overlapsProfileTrigger: boolean;
              panelBottom: number;
              panelRight: number;
              panelLeft: number;
              nestedScrollCount: number;
              clippedLabels: number;
            }>(`(() => {
              const trigger = document.querySelector('#profile-menu-panel button[aria-label="Choose appearance"]');
              const panelId = trigger.getAttribute('aria-controls');
              const panel = document.getElementById(panelId);
              const profileBtn = document.querySelector('button[aria-label="Open profile menu"]');
              const header = document.querySelector('header');
              const pr = panel.getBoundingClientRect();
              const tr = profileBtn.getBoundingClientRect();
              const hr = header.getBoundingClientRect();
              const xOverlap = Math.max(0, Math.min(pr.right, tr.right) - Math.max(pr.left, tr.left));
              const yOverlap = Math.max(0, Math.min(pr.bottom, tr.bottom) - Math.max(pr.top, tr.top));
              const nestedScrollCount = Array.from(panel.querySelectorAll('[role="radiogroup"]')).filter(
                (el) => getComputedStyle(el).overflowY === 'auto' || getComputedStyle(el).overflowY === 'scroll',
              ).length;
              const labels = Array.from(panel.querySelectorAll('.text-reflow'));
              const clippedLabels = labels.filter((s) => s.scrollWidth > s.clientWidth + 1.5).length;
              return {
                isOpen: !panel.hidden && trigger.getAttribute('aria-expanded') === 'true',
                clearsHeader: pr.top >= hr.bottom + 8,
                overlapsProfileTrigger: xOverlap > 1 && yOverlap > 1,
                panelBottom: pr.bottom,
                panelRight: pr.right,
                panelLeft: pr.left,
                nestedScrollCount,
                clippedLabels,
              };
            })()`);

            expect(pickerMetrics.isOpen).toBe(true);
            expect(pickerMetrics.clearsHeader).toBe(true);
            expect(pickerMetrics.overlapsProfileTrigger).toBe(false);
            expect(pickerMetrics.panelBottom).toBeLessThanOrEqual(812 + 1.5);
            expect(pickerMetrics.panelRight).toBeLessThanOrEqual(375 + 1.5);
            expect(pickerMetrics.panelLeft).toBeGreaterThanOrEqual(-1.5);
            expect(pickerMetrics.nestedScrollCount).toBe(0);
            expect(pickerMetrics.clippedLabels).toBe(0);
          }

          // Close the real compact ThemePicker & profile PopoverDialog
          await cdp.eval(`(() => {
            document.querySelector('button[aria-label="Close appearance picker"]').click();
            document.querySelector('button[aria-label="Open profile menu"]').click();
          })()`);

          // 3. Verify REAL +page.svelte 320x568 mobile nav stays 1 row at 100% & wraps without covering main content at 200%
          await cdp.send("Emulation.setDeviceMetricsOverride", {
            width: 320,
            height: 568,
            deviceScaleFactor: 2,
            mobile: false,
          });
          await cdp.eval(`document.getElementById('mode-override').textContent = ''`);
          const nav320Baseline = await cdp.eval<{
            rows: number;
            overflowPx: number;
            coversMainBottom: boolean;
          }>(`(() => {
            const nav = document.querySelector('nav[aria-label="Mobile navigation"]');
            const buttons = Array.from(nav.querySelectorAll('button'));
            const rows = new Set(buttons.map((b) => Math.round(b.getBoundingClientRect().top))).size;
            window.scrollTo(0, document.documentElement.scrollHeight);
            const mainRect = document.getElementById('main-content').getBoundingClientRect();
            const navRect = nav.getBoundingClientRect();
            return {
              rows,
              overflowPx: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
              coversMainBottom: mainRect.bottom > navRect.top + 1,
            };
          })()`);
          expect(nav320Baseline).toEqual({
            rows: 1,
            overflowPx: 0,
            coversMainBottom: false,
          });

          // A wider system font and a large saved count must not push
          // Settings onto its own row or clip the count inside the button.
          const wideNav = await cdp.eval(`(() => {
            const nav = document.querySelector('nav[aria-label="Mobile navigation"]');
            const buttons = Array.from(nav.querySelectorAll('button'));
            const count = nav.querySelector('.badge').firstChild;
            const original = count.nodeValue;
            const override = document.getElementById('mode-override');
            try {
              override.textContent = 'nav[aria-label="Mobile navigation"] button { font-family: "DejaVu Sans", sans-serif; letter-spacing: 0.04em; }';
              count.nodeValue = '99999';
              return {
                rows: new Set(buttons.map(b => Math.round(b.getBoundingClientRect().top))).size,
                overflow: buttons.filter(b => b.scrollWidth > b.clientWidth + 1 || b.scrollHeight > b.clientHeight + 1).length,
              };
            } finally {
              count.nodeValue = original;
              override.textContent = '';
            }
          })()`);
          expect(wideNav).toEqual({ rows: 1, overflow: 0 });

          await cdp.eval(
            `document.getElementById('mode-override').textContent = 'html { font-size: 200% !important; }'`,
          );
          const nav320Zoomed = await cdp.eval<{
            rows: number;
            overflowPx: number;
            coversMainBottom: boolean;
          }>(`(() => {
            const nav = document.querySelector('nav[aria-label="Mobile navigation"]');
            const buttons = Array.from(nav.querySelectorAll('button'));
            const rows = new Set(buttons.map((b) => Math.round(b.getBoundingClientRect().top))).size;
            window.scrollTo(0, document.documentElement.scrollHeight);
            const mainRect = document.getElementById('main-content').getBoundingClientRect();
            const navRect = nav.getBoundingClientRect();
            return {
              rows,
              overflowPx: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
              coversMainBottom: mainRect.bottom > navRect.top + 1,
            };
          })()`);
          expect(nav320Zoomed.rows).toBeGreaterThanOrEqual(2);
          expect(nav320Zoomed.overflowPx).toBeLessThanOrEqual(1);
          expect(nav320Zoomed.coversMainBottom).toBe(false);

          // 4. Audit EVERY visible .btn across REAL views and routes at 320x568 with 200% font size + WCAG 1.4.12 text spacing
          const zoomAndSpacingCss =
            "html { font-size: 200% !important; } * { line-height: 1.5 !important; letter-spacing: 0.12em !important; word-spacing: 0.16em !important; }";
          await cdp.eval(
            `document.getElementById('mode-override').textContent = ${JSON.stringify(zoomAndSpacingCss)}`,
          );

          const checkVisibleButtons = async (
            surfaceLabel: string,
            { checkPageOverflow = true }: { checkPageOverflow?: boolean } = {},
          ) => {
            const report = await cdp.eval<{
              clippedButtons: string[];
              pageOverflowPx: number;
            }>(`(() => {
              // Open closed <details> disclosures so nested action buttons (source filters, revoke, unlink) are measured too
              for (const details of document.querySelectorAll('details')) {
                details.open = true;
              }
              const clippedButtons = [];
              for (const btn of document.querySelectorAll('.btn')) {
                const rects = btn.getClientRects();
                if (!rects.length) continue;
                const cs = getComputedStyle(btn);
                if (cs.visibility === 'hidden' || cs.display === 'none') continue;
                if (btn.classList.contains('sr-only')) continue;
                if (btn.scrollWidth > btn.clientWidth + 2) {
                  clippedButtons.push((btn.textContent || btn.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' '));
                }
              }
              return {
                clippedButtons,
                pageOverflowPx: Math.max(0, document.documentElement.scrollWidth - window.innerWidth),
              };
            })()`);
            expect(report.clippedButtons, `${surfaceLabel} clipped buttons`).toEqual([]);
            if (checkPageOverflow) {
              expect(report.pageOverflowPx, `${surfaceLabel} page overflow`).toBeLessThanOrEqual(1.5);
            }
          };

          // Select a digest pick so "Add 1 to shortlist" renders in Discover
          await cdp.eval(`(() => {
            const cb = document.querySelector('input[type="checkbox"][aria-label*="for shortlist"]');
            if (cb && !cb.checked) cb.click();
          })()`);
          await checkVisibleButtons("home:discover");

          for (const navLabel of ["Saved", "History", "Sources", "Settings"]) {
            await cdp.eval(`(() => {
              const btn = Array.from(document.querySelectorAll('nav[aria-label="Mobile navigation"] button'))
                .find((b) => b.textContent.includes(${JSON.stringify(navLabel)}));
              btn.click();
            })()`);
            await new Promise((r) => setTimeout(r, 40));
            await checkVisibleButtons(`home:${navLabel.toLowerCase()}`);
          }

          // Switch History to Read filter so async read history + "Retry scoring" + "Load more books" render
          await cdp.eval(`(() => {
            const historyBtn = Array.from(document.querySelectorAll('nav[aria-label="Mobile navigation"] button'))
              .find((b) => b.textContent.includes('History'));
            historyBtn.click();
          })()`);
          await new Promise((r) => setTimeout(r, 30));
          await cdp.eval(`(() => {
            const readBtn = Array.from(document.querySelectorAll('button'))
              .find((b) => (b.textContent || '').trim().startsWith('Read ('));
            readBtn?.click();
          })()`);
          await new Promise((r) => setTimeout(r, 80));
          await checkVisibleButtons("home:history-read");

          // Mount REAL login (setup & OIDC), account, admin, and +error routes and verify 0 clipped .btn at 320px 200% + 1.4.12
          await cdp.eval(
            `window.__harness.mountRoute('login', { data: { setup_required: true, oidc_enabled: false, next: '/', error: '' }, form: null })`,
          );
          await checkVisibleButtons("login:setup");

          await cdp.eval(
            `window.__harness.mountRoute('login', { data: { setup_required: false, oidc_enabled: true, next: '/', error: '' }, form: null })`,
          );
          await checkVisibleButtons("login:oidc");

          await cdp.eval(
            `window.__harness.mountRoute('account', {
              data: {
                user: { id: 'u-1', username: 'alexandra', display_name: 'Alexandra', role: 'admin', profile_id: 'p-1' },
                forcePasswordChange: false,
                reauthenticationRequired: false,
                linkError: false,
                identityLinked: false,
                oidcEnabled: true,
                methods: {
                  password_enabled: true,
                  oidc_identities: [{ id: 1, issuer: 'https://auth.example.org/application/o/bookward/', email: 'alexandra@example.org' }],
                },
                sessions: [
                  {
                    id: 'sess-current',
                    current: true,
                    created_at: '2026-11-24T01:00:00Z',
                    last_seen_at: '2026-11-24T02:00:00Z',
                    expires_at: '2026-12-24T02:00:00Z',
                    user_agent_summary: 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0',
                    ip_prefix: '2001:db8:85a3:0000::/64',
                  },
                ],
              },
              form: null,
            })`,
          );
          await checkVisibleButtons("account", { checkPageOverflow: true });

          await cdp.eval(
            `window.__harness.mountRoute('admin', {
              data: {
                user: { id: 'u-1', username: 'alexandra', display_name: 'Alexandra', role: 'admin', profile_id: 'p-1' },
                current_user_id: 'u-1',
                accounts: [
                  {
                    id: 'u-1',
                    username: 'alexandra',
                    display_name: 'Alexandra',
                    role: 'admin',
                    status: 'active',
                    has_restore_journal: true,
                    locked_bucket_count: 2,
                    lockout_retry_after_seconds: 900,
                    recent_failed_attempts: 5,
                  },
                  {
                    id: 'u-2',
                    username: 'marcus-reader-long-identifier',
                    display_name: 'Marcus Reader',
                    role: 'user',
                    status: 'active',
                    password_enabled: false,
                    oidc_identity_count: 1,
                    recent_failed_attempts: 3,
                  },
                ],
                unattached_fenced_profiles: [
                  {
                    profile_id: 'fenced-profile-9f8e7d6c5b4a3f2e1d0c',
                    book_count: 42,
                    read_count: 19,
                    source_count: 4,
                  },
                ],
                identityBackup: {
                  enabled: true,
                  interval_hours: 24,
                  retention_count: 7,
                  retention_enabled: true,
                  last_success_at: '2026-11-24T02:00:00Z',
                  last_error: null,
                  next_backup_at: '2026-11-25T02:00:00Z',
                  recovery_hold: true,
                  recovery_hold_at: '2026-11-28T18:30:00Z',
                  backups: [],
                },
              },
              form: null,
            })`,
          );
          await checkVisibleButtons("admin", { checkPageOverflow: true });

          await cdp.eval(
            `window.__harness.mountRoute('error', {}, { status: 404, error: { message: 'Not found' } })`,
          );
          await checkVisibleButtons("error:404", { checkPageOverflow: true });

          await cdp.eval(
            `window.__harness.mountRoute('error', {}, { status: 503, error: { message: 'Service secret mismatch', code: 'service_auth_mismatch' } })`,
          );
          await checkVisibleButtons("error:503", { checkPageOverflow: true });

          // 5. Remount REAL +page.svelte and verify ModalDialog (Mark Read & Librarr) reflow + single-scroll + focus trapping
          await cdp.eval(
            `window.__harness.mountRoute('home', { data: ${JSON.stringify(homeData)}, form: null }, { href: '${baseUrl}/?view=saved' })`,
          );

          // Verify Mark Read ModalDialog at 320x568 under 200% font size + WCAG 1.4.12 text spacing
          await cdp.eval(
            `document.getElementById('mode-override').textContent = ${JSON.stringify(zoomAndSpacingCss)}`,
          );
          await cdp.eval(`(() => {
            const markBtn = document.querySelector('button[aria-label^="Mark Read:"]');
            markBtn.focus();
            markBtn.click();
          })()`);
          const markReadModalMetrics = await cdp.eval<{
            isModalTopLayer: boolean;
            clippedTextCount: number;
            clippedButtonCount: number;
            restoredFocusStartsWithMarkRead: boolean;
          }>(`(async () => {
            for (let i = 0; i < 30 && !document.querySelector('dialog[open][aria-labelledby="mark-read-title"]'); i++) {
              await new Promise((r) => setTimeout(r, 20));
            }
            const dialog = document.querySelector('dialog[open][aria-labelledby="mark-read-title"]');
            const isModalTopLayer = Boolean(dialog && dialog.matches(':modal'));
            const clippedTextCount = Array.from(dialog.querySelectorAll('.text-reflow')).filter(
              (el) => el.scrollWidth > el.clientWidth + 2,
            ).length;
            const clippedButtonCount = Array.from(dialog.querySelectorAll('.btn')).filter(
              (btn) => btn.getClientRects().length > 0 && btn.scrollWidth > btn.clientWidth + 2,
            ).length;
            dialog.dispatchEvent(new Event('cancel', { cancelable: true }));
            for (let i = 0; i < 15 && document.querySelector('dialog[open][aria-labelledby="mark-read-title"]'); i++) {
              await new Promise((r) => setTimeout(r, 20));
            }
            return {
              isModalTopLayer,
              clippedTextCount,
              clippedButtonCount,
              restoredFocusStartsWithMarkRead: (document.activeElement?.getAttribute('aria-label') ?? '').startsWith('Mark Read:'),
            };
          })()`);
          expect(markReadModalMetrics).toEqual({
            isModalTopLayer: true,
            clippedTextCount: 0,
            clippedButtonCount: 0,
            restoredFocusStartsWithMarkRead: true,
          });

          // Switch back to Discover and verify Librarr ModalDialog at 320x568 + 200% font size has NO nested header scroll and Close stays pinned
          await cdp.eval(
            `window.__harness.mountRoute('home', { data: ${JSON.stringify(homeData)}, form: null }, { href: '${baseUrl}/' })`,
          );
          await cdp.eval(
            `document.getElementById('mode-override').textContent = 'html { font-size: 200% !important; }'`,
          );
          await cdp.eval(`(() => {
            document.body.style.overflow = 'auto';
            const findBtn = document.querySelector('button[aria-label^="Find:"]');
            findBtn.focus();
            findBtn.click();
          })()`);

          for (let attempt = 0; attempt < 60; attempt++) {
            const count = await cdp.eval<number>(
              "document.querySelectorAll('dialog[open][aria-labelledby=\"librarr-search-title\"] article').length",
            );
            if (count === 8) break;
            await new Promise((r) => setTimeout(r, 30));
          }

          const mobileLibrarrHeader = await cdp.eval<{
            isModalTopLayer: boolean;
            headerOverflowY: string;
            dialogOverflowY: string;
            bodyOverflowY: string;
            closeVisible: boolean;
            bulkButtonClipped: boolean;
          }>(`(() => {
            const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
            const [header, body] = Array.from(dialog.children);
            const closeBtn = dialog.querySelector('button[aria-label="Close Librarr search"]');
            const bulkBtn = Array.from(body.querySelectorAll('button')).find((b) =>
              (b.textContent || '').includes('Add high-confidence matches'),
            );
            const dr = dialog.getBoundingClientRect();
            const cr = closeBtn.getBoundingClientRect();
            return {
              isModalTopLayer: dialog.matches(':modal'),
              headerOverflowY: getComputedStyle(header).overflowY,
              dialogOverflowY: getComputedStyle(dialog).overflowY,
              bodyOverflowY: getComputedStyle(body).overflowY,
              closeVisible: cr.top >= dr.top - 1 && cr.bottom <= dr.bottom + 1 && cr.right <= dr.right + 1,
              bulkButtonClipped: bulkBtn ? bulkBtn.scrollWidth > bulkBtn.clientWidth + 2 : true,
            };
          })()`);
          expect(mobileLibrarrHeader).toEqual({
            isModalTopLayer: true,
            headerOverflowY: "visible",
            dialogOverflowY: "hidden",
            bodyOverflowY: "auto",
            closeVisible: true,
            bulkButtonClipped: false,
          });

          // Switch to 1280x800 + WCAG 1.4.12 text spacing to verify desktop header wrapping, Librarr ModalDialog scroll bounds, and REAL modalFocus Tab/Shift+Tab/destroy
          await cdp.send("Emulation.setDeviceMetricsOverride", {
            width: 1280,
            height: 800,
            deviceScaleFactor: 2,
            mobile: false,
          });
          await cdp.eval(
            `document.getElementById('mode-override').textContent = '* { line-height: 1.5 !important; letter-spacing: 0.12em !important; word-spacing: 0.16em !important; } p { margin-bottom: 2em !important; }'`,
          );

          const modalAndFocusMetrics = await cdp.eval<{
            headerOverlapCount: number;
            lockedBodyOverflow: string;
            clipPx: number;
            lastAddExposed: boolean;
            initialFocusLabel: string;
            wrappedForwardLabel: string;
            wrappedBackwardIsLastAdd: boolean;
            restoredOverflow: string;
            restoredFocusStartsWithFind: boolean;
          }>(`(async () => {
            const navBtns = Array.from(document.querySelectorAll('nav[aria-label="Primary navigation"] button'));
            const actBtns = [
              document.querySelector('button[aria-label="Refresh recommendations"]'),
              document.querySelector('button[aria-label="Open profile menu"]'),
            ];
            let headerOverlapCount = 0;
            for (const nb of navBtns) {
              const nr = nb.getBoundingClientRect();
              for (const ab of actBtns) {
                const ar = ab.getBoundingClientRect();
                const xo = Math.max(0, Math.min(nr.right, ar.right) - Math.max(nr.left, ar.left));
                const yo = Math.max(0, Math.min(nr.bottom, ar.bottom) - Math.max(nr.top, ar.top));
                if (xo > 1 && yo > 1) headerOverlapCount++;
              }
            }

            const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
            const lockedBodyOverflow = document.body.style.overflow;
            const initialFocusLabel = document.activeElement?.getAttribute('aria-label') ?? '';

            const [, body] = Array.from(dialog.children);
            const dr = dialog.getBoundingClientRect();
            const br = body.getBoundingClientRect();
            const clipPx = Math.max(0, br.bottom - dr.bottom);
            body.scrollTop = body.scrollHeight;
            const addBtns = Array.from(body.querySelectorAll('article button'));
            const lastAdd = addBtns[addBtns.length - 1];
            const lr = lastAdd.getBoundingClientRect();
            const lastAddExposed = lr.bottom <= br.bottom + 1.5 && lr.top >= br.top - 1.5;

            const closeBtn = dialog.querySelector('button[aria-label="Close Librarr search"]');

            // Exercise REAL ModalDialog / modalFocus keydown listener attached to <dialog>
            lastAdd.focus();
            dialog.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true }));
            const wrappedForwardLabel = document.activeElement?.getAttribute('aria-label') ?? '';

            closeBtn.focus();
            dialog.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true, bubbles: true, cancelable: true }));
            const wrappedBackwardIsLastAdd = document.activeElement === lastAdd;

            // Close the real ModalDialog and verify synchronous focusTrap/showModal cleanup
            closeBtn.click();
            for (let i = 0; i < 15 && document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]'); i++) {
              await new Promise((r) => setTimeout(r, 20));
            }

            return {
              headerOverlapCount,
              lockedBodyOverflow,
              clipPx: Math.round(clipPx * 10) / 10,
              lastAddExposed,
              initialFocusLabel,
              wrappedForwardLabel,
              wrappedBackwardIsLastAdd,
              restoredOverflow: document.body.style.overflow,
              restoredFocusStartsWithFind: (document.activeElement?.getAttribute('aria-label') ?? '').startsWith('Find:'),
            };
          })()`);

          expect(modalAndFocusMetrics).toEqual({
            headerOverlapCount: 0,
            lockedBodyOverflow: "hidden",
            clipPx: 0,
            lastAddExposed: true,
            initialFocusLabel: "Search Librarr by title or author",
            wrappedForwardLabel: "Close Librarr search",
            wrappedBackwardIsLastAdd: true,
            restoredOverflow: "auto",
            restoredFocusStartsWithFind: true,
          });

          // 6. Verify WCAG 1.4.10 Reflow at 320x256 (100% font size) across Settings, LibrarrModal error URL, /account, /admin, and +error
          await cdp.send("Emulation.setDeviceMetricsOverride", {
            width: 320,
            height: 256,
            deviceScaleFactor: 2,
            mobile: false,
          });
          await cdp.eval(`document.getElementById('mode-override').textContent = ''`);

          // 6a. Settings at 320x256 with recovery hold + API tokens inline <code>
          const settingsHoldData = {
            ...homeData,
            backupStatus: {
              ...homeData.backupStatus,
              recovery_hold: true,
              recovery_hold_at: "2026-11-24T02:00:00Z",
            },
          };
          await cdp.eval(
            `window.__harness.mountRoute('home', { data: ${JSON.stringify(settingsHoldData)}, form: null }, { href: '${baseUrl}/?view=settings' })`,
          );
          await new Promise((r) => setTimeout(r, 40));

          const settingsReflow320 = await cdp.eval<{
            scrollWidth: number;
            matchedCodeSnippets: string[];
            nonNormalCodeCount: number;
            clippedCodeSnippets: string[];
          }>(`(() => {
            // Reveal every tab's sections so one pass covers all of Settings
            for (const el of document.querySelectorAll('#settings-active-panel [hidden]')) el.hidden = false;
            for (const details of document.querySelectorAll('details')) {
              details.open = true;
            }
            const codes = Array.from(document.querySelectorAll('#main-content code')).filter(
              (el) => el.getClientRects().length > 0 && !el.closest('pre'),
            );
            const nonNormalCodeCount = codes.filter(
              (el) => getComputedStyle(el).whiteSpace !== 'normal',
            ).length;
            const clippedCodeSnippets = codes
              .filter((el) => {
                const rect = el.getBoundingClientRect();
                const parent = el.parentElement;
                return (
                  rect.right > 320 + 1.5 ||
                  rect.left < -1.5 ||
                  (parent ? parent.scrollWidth > parent.clientWidth + 2 : false)
                );
              })
              .map((el) => (el.textContent || '').trim());
            const expectedTargets = [
              'afterword_engine.auth_admin release-hold',
              'Authorization: Bearer <token>',
              'bkw_live_98ab…',
              'to-read',
              'currently-reading',
            ];
            const matchedCodeSnippets = expectedTargets.filter((snippet) =>
              codes.some((el) => (el.textContent || '').includes(snippet)),
            );
            return {
              scrollWidth: document.documentElement.scrollWidth,
              matchedCodeSnippets,
              nonNormalCodeCount,
              clippedCodeSnippets,
            };
          })()`);
          expect(settingsReflow320.scrollWidth).toBeLessThanOrEqual(320);
          expect(settingsReflow320.matchedCodeSnippets).toEqual([
            "afterword_engine.auth_admin release-hold",
            "Authorization: Bearer <token>",
            "bkw_live_98ab…",
            "to-read",
            "currently-reading",
          ]);
          expect(settingsReflow320.nonNormalCodeCount).toBe(0);
          expect(settingsReflow320.clippedCodeSnippets).toEqual([]);

          // 6b. LibrarrModal search error with long unbroken URL at 320x256
          await cdp.eval(
            `window.__harness.mountRoute('home', { data: ${JSON.stringify(homeData)}, form: null }, { href: '${baseUrl}/' })`,
          );
          await cdp.eval(`(() => {
            const findBtn = document.querySelector('button[aria-label^="Find:"]');
            findBtn.click();
          })()`);
          for (let attempt = 0; attempt < 40; attempt++) {
            const opened = await cdp.eval<boolean>(
              "Boolean(document.querySelector('dialog[open][aria-labelledby=\"librarr-search-title\"] input[aria-label=\"Search Librarr by title or author\"]'))",
            );
            if (opened) break;
            await new Promise((r) => setTimeout(r, 25));
          }
          await cdp.eval(`(() => {
            const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
            const input = dialog.querySelector('input[aria-label="Search Librarr by title or author"]');
            input.value = 'gateway-error-320x256';
            input.dispatchEvent(new Event('input', { bubbles: true }));
            dialog.querySelector('form button[type="submit"]').click();
          })()`);
          for (let attempt = 0; attempt < 40; attempt++) {
            const hasAlert = await cdp.eval<boolean>(
              "Boolean(document.querySelector('dialog[open][aria-labelledby=\"librarr-search-title\"] [role=\"alert\"] span.text-reflow'))",
            );
            if (hasAlert) break;
            await new Promise((r) => setTimeout(r, 25));
          }

          const librarrErrorReflow320 = await cdp.eval<{
            scrollWidth: number;
            hasLongUrl: boolean;
            spanScrollMatchesClient: boolean;
            fitsInsideDialog: boolean;
          }>(`(() => {
            const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
            const span = dialog.querySelector('[role="alert"] span.text-reflow');
            const dr = dialog.getBoundingClientRect();
            const sr = span.getBoundingClientRect();
            const closeBtn = dialog.querySelector('button[aria-label="Close Librarr search"]');
            closeBtn.click();
            return {
              scrollWidth: document.documentElement.scrollWidth,
              hasLongUrl: (span.textContent || '').includes('https://librarr-internal-gateway.cluster.example.org/'),
              spanScrollMatchesClient: span.scrollWidth === span.clientWidth,
              fitsInsideDialog: sr.right <= dr.right + 1 && sr.left >= dr.left - 1,
            };
          })()`);
          expect(librarrErrorReflow320).toEqual({
            scrollWidth: 320,
            hasLongUrl: true,
            spanScrollMatchesClient: true,
            fitsInsideDialog: true,
          });

          // 6c. /account connected OIDC rows and disclosures at 320x256
          await cdp.eval(
            `window.__harness.mountRoute('account', {
              data: {
                user: { id: 'u-1', username: 'alexandra-montgomery-archivist', display_name: 'Alexandra Montgomery-Archivist', role: 'admin', profile_id: 'p-1' },
                forcePasswordChange: false,
                reauthenticationRequired: false,
                linkError: false,
                identityLinked: false,
                oidcEnabled: true,
                methods: {
                  password_enabled: true,
                  oidc_identities: [
                    {
                      id: 1,
                      issuer: 'https://sso-identity-gateway.enterprise.example.org/application/o/bookward-production-tenant/',
                      email: 'alexandra.montgomery.archivist+bookward-sso@enterprise-mail.example.org',
                    },
                  ],
                },
                sessions: [
                  {
                    id: 'sess-current',
                    current: true,
                    created_at: '2026-11-24T01:00:00Z',
                    last_seen_at: '2026-11-24T02:00:00Z',
                    expires_at: '2026-12-24T02:00:00Z',
                    user_agent_summary: 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0',
                    ip_prefix: '2001:db8:85a3:0000::/64',
                  },
                ],
              },
              form: null,
            })`,
          );
          const accountReflow320 = await cdp.eval<{
            scrollWidth: number;
            clippedElements: string[];
          }>(`(() => {
            for (const details of document.querySelectorAll('details')) {
              details.open = true;
            }
            const clippedElements = Array.from(document.querySelectorAll('.text-reflow, .btn'))
              .filter((el) => el.getClientRects().length > 0 && el.scrollWidth > el.clientWidth + 2)
              .map((el) => (el.textContent || '').trim().slice(0, 60));
            return {
              scrollWidth: document.documentElement.scrollWidth,
              clippedElements,
            };
          })()`);
          expect(accountReflow320.scrollWidth).toBeLessThanOrEqual(320);
          expect(accountReflow320.clippedElements).toEqual([]);

          // 6d. /admin account cards, reset-password wrappers, fenced profiles, and recovery-hold <code> at 320x256
          await cdp.eval(
            `window.__harness.mountRoute('admin', {
              data: {
                user: { id: 'u-1', username: 'alexandra', display_name: 'Alexandra', role: 'admin', profile_id: 'p-1' },
                current_user_id: 'u-1',
                accounts: [
                  {
                    id: 'u-1',
                    username: 'alexandra-montgomery-archivist',
                    display_name: 'Alexandra Montgomery-Archivist',
                    role: 'admin',
                    status: 'active',
                    has_restore_journal: true,
                    locked_bucket_count: 2,
                    lockout_retry_after_seconds: 900,
                    recent_failed_attempts: 5,
                  },
                  {
                    id: 'u-2',
                    username: 'marcus-aurelius-reader-account',
                    display_name: 'Marcus Aurelius Reader Account',
                    role: 'user',
                    status: 'active',
                    password_enabled: false,
                    oidc_identity_count: 1,
                    recent_failed_attempts: 3,
                  },
                ],
                unattached_fenced_profiles: [
                  {
                    profile_id: 'fenced-profile-9f8e7d6c5b4a3f2e1d0c9b8a',
                    book_count: 42,
                    read_count: 19,
                    source_count: 4,
                  },
                ],
                identityBackup: {
                  enabled: true,
                  interval_hours: 24,
                  retention_count: 7,
                  retention_enabled: true,
                  last_success_at: '2026-11-24T02:00:00Z',
                  last_error: null,
                  next_backup_at: '2026-11-25T02:00:00Z',
                  recovery_hold: true,
                  recovery_hold_at: '2026-11-28T18:30:00Z',
                  backups: [],
                },
              },
              form: null,
            })`,
          );
          const adminReflow320 = await cdp.eval<{
            scrollWidth: number;
            matchedCodeSnippets: string[];
            nonNormalCodeCount: number;
            clippedCodeSnippets: string[];
            clippedElements: string[];
          }>(`(() => {
            for (const details of document.querySelectorAll('details')) {
              details.open = true;
            }
            const codes = Array.from(document.querySelectorAll('code')).filter(
              (el) => el.getClientRects().length > 0 && !el.closest('pre'),
            );
            const nonNormalCodeCount = codes.filter(
              (el) => getComputedStyle(el).whiteSpace !== 'normal',
            ).length;
            const clippedCodeSnippets = codes
              .filter((el) => {
                const rect = el.getBoundingClientRect();
                const parent = el.parentElement;
                return (
                  rect.right > 320 + 1.5 ||
                  rect.left < -1.5 ||
                  (parent ? parent.scrollWidth > parent.clientWidth + 2 : false)
                );
              })
              .map((el) => (el.textContent || '').trim());
            const expectedTargets = [
              'auth-registry',
              'afterword_engine.auth_admin release-hold auth --confirm',
            ];
            const matchedCodeSnippets = expectedTargets.filter((snippet) =>
              codes.some((el) => (el.textContent || '').includes(snippet)),
            );
            const clippedElements = Array.from(document.querySelectorAll('.text-reflow, .btn'))
              .filter((el) => el.getClientRects().length > 0 && el.scrollWidth > el.clientWidth + 2)
              .map((el) => (el.textContent || '').trim().slice(0, 60));
            return {
              scrollWidth: document.documentElement.scrollWidth,
              matchedCodeSnippets,
              nonNormalCodeCount,
              clippedCodeSnippets,
              clippedElements,
            };
          })()`);
          expect(adminReflow320.scrollWidth).toBeLessThanOrEqual(320);
          expect(adminReflow320.matchedCodeSnippets).toEqual([
            "auth-registry",
            "afterword_engine.auth_admin release-hold auth --confirm",
          ]);
          expect(adminReflow320.nonNormalCodeCount).toBe(0);
          expect(adminReflow320.clippedCodeSnippets).toEqual([]);
          expect(adminReflow320.clippedElements).toEqual([]);

          // 6e. +error.svelte service_auth_mismatch inline <code> at 320x256
          await cdp.eval(
            `window.__harness.mountRoute('error', {}, { status: 503, error: { message: 'Service secret mismatch', code: 'service_auth_mismatch' } })`,
          );
          const errorReflow320 = await cdp.eval<{
            scrollWidth: number;
            matchedCodeSnippets: string[];
            nonNormalCodeCount: number;
            clippedCodeSnippets: string[];
          }>(`(() => {
            for (const details of document.querySelectorAll('details')) {
              details.open = true;
            }
            const codes = Array.from(document.querySelectorAll('code')).filter(
              (el) => el.getClientRects().length > 0 && !el.closest('pre'),
            );
            const nonNormalCodeCount = codes.filter(
              (el) => getComputedStyle(el).whiteSpace !== 'normal',
            ).length;
            const clippedCodeSnippets = codes
              .filter((el) => {
                const rect = el.getBoundingClientRect();
                const parent = el.parentElement;
                return (
                  rect.right > 320 + 1.5 ||
                  rect.left < -1.5 ||
                  (parent ? parent.scrollWidth > parent.clientWidth + 2 : false)
                );
              })
              .map((el) => (el.textContent || '').trim());
            const expectedTargets = ['ENGINE_SERVICE_SECRET', 'AFTERWORD_SERVICE_SECRET'];
            const matchedCodeSnippets = expectedTargets.filter((snippet) =>
              codes.some((el) => (el.textContent || '').includes(snippet)),
            );
            return {
              scrollWidth: document.documentElement.scrollWidth,
              matchedCodeSnippets,
              nonNormalCodeCount,
              clippedCodeSnippets,
            };
          })()`);
          expect(errorReflow320.scrollWidth).toBeLessThanOrEqual(320);
          expect(errorReflow320.matchedCodeSnippets).toEqual([
            "ENGINE_SERVICE_SECRET",
            "AFTERWORD_SERVICE_SECRET",
          ]);
          expect(errorReflow320.nonNormalCodeCount).toBe(0);
          expect(errorReflow320.clippedCodeSnippets).toEqual([]);
        });
      });
    },
    90_000,
  );

  it(
    "syncs sticky-shell scroll-padding and toast anchoring via ResizeObserver, yields Escape precedence, clears undo banners on view switch, demotes at 320x568 200%, and passes Tab/Shift+Tab focus sweeps across all 5 reader views",
    async () => {
      const chromeBinary = resolveChromeBinary();
      const assets = await buildRealComponentHarness();
      const homeData = {
        ...createHomeFixtureData(),
        digestReview: { requested: false, ids: [], books: [] },
      };

      await withHarnessServer(assets, async (baseUrl) => {
        await withHeadlessChrome(chromeBinary, async (cdp) => {
          const pressKey = async (
            key: "Tab" | "Escape",
            { shift = false }: { shift?: boolean } = {},
          ) => {
            const vk = key === "Tab" ? 9 : 27;
            const modifiers = shift ? 8 : 0;
            await cdp.send("Input.dispatchKeyEvent", {
              type: "keyDown",
              key,
              code: key,
              windowsVirtualKeyCode: vk,
              nativeVirtualKeyCode: vk,
              modifiers,
            });
            await cdp.send("Input.dispatchKeyEvent", {
              type: "keyUp",
              key,
              code: key,
              windowsVirtualKeyCode: vk,
              nativeVirtualKeyCode: vk,
              modifiers,
            });
          };

          await cdp.send("Emulation.setDeviceMetricsOverride", {
            width: 375,
            height: 812,
            deviceScaleFactor: 2,
            mobile: false,
          });
          await cdp.send("Page.navigate", { url: baseUrl });

          for (let attempt = 0; attempt < 300; attempt++) {
            const ready = await cdp.eval<boolean>(
              "typeof window.__harness?.mountRoute === 'function'",
            );
            if (ready) break;
            await new Promise((r) => setTimeout(r, 50));
          }

          await cdp.eval(
            `window.__harness.mountRoute('home', { data: ${JSON.stringify(homeData)}, form: null }, { href: '${baseUrl}/' })`,
          );

          // 1 & 2. Verify ResizeObserver scroll-padding and toast anchoring across 280px–1280px from 100% to 200%
          const viewportChecks: Array<{ width: number; height: number; fontPct: number }> = [
            { width: 280, height: 812, fontPct: 100 },
            { width: 280, height: 812, fontPct: 200 },
            { width: 375, height: 812, fontPct: 100 },
            { width: 375, height: 812, fontPct: 200 },
            { width: 768, height: 900, fontPct: 100 },
            { width: 768, height: 900, fontPct: 200 },
            { width: 1280, height: 800, fontPct: 100 },
            { width: 1280, height: 800, fontPct: 200 },
          ];

          for (const { width, height, fontPct } of viewportChecks) {
            await cdp.send("Emulation.setDeviceMetricsOverride", {
              width,
              height,
              deviceScaleFactor: 2,
              mobile: false,
            });
            await cdp.eval(`(async () => {
              window.scrollTo(0, 0);
              if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
              document.getElementById('mode-override').textContent = ${JSON.stringify(
                `${fontPct === 100 ? "" : `html { font-size: ${fontPct}% !important; } `}* { transition: none !important; animation: none !important; }`,
              )};
              window.__harness.setForm({
                id: 101,
                undo_id: 901,
                message: 'Saved The Long Way to a Small, Angry Planet to shortlist.',
              });
              await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
            })()`);

            const metrics = await cdp.eval<{
              demoted: boolean;
              headerHeight: number;
              headerBottom: number;
              mobileNavHeight: number;
              toastTop: number;
              toastRightGap: number;
              toastBottom: number;
              toastHeight: number;
              scrollPaddingTop: number;
              scrollPaddingBottom: number;
              headerPos: string;
              navPos: string;
            }>(`(() => {
              const shell = document.querySelector('[data-sticky-shell]');
              const header = shell.querySelector(':scope > header');
              const nav = shell.querySelector(':scope > nav[aria-label="Mobile navigation"]');
              const toast = shell.querySelector('[data-sticky-toast-stack]');
              const rootCs = getComputedStyle(document.documentElement);
              const navCs = getComputedStyle(nav);
              const hr = header.getBoundingClientRect();
              const nr = navCs.display === 'none' ? { height: 0 } : nav.getBoundingClientRect();
              const tr = toast.getBoundingClientRect();
              return {
                demoted: shell.getAttribute('data-sticky-demoted') === 'true',
                headerHeight: hr.height,
                headerBottom: hr.bottom,
                mobileNavHeight: nr.height,
                toastTop: tr.top,
                toastRightGap: document.documentElement.clientWidth - tr.right,
                toastBottom: tr.bottom,
                toastHeight: tr.height,
                scrollPaddingTop: parseFloat(rootCs.scrollPaddingTop) || 0,
                scrollPaddingBottom: parseFloat(rootCs.scrollPaddingBottom) || 0,
                headerPos: getComputedStyle(header).position,
                navPos: navCs.position,
              };
            })()`);

            const label = `${width}x${height}@${fontPct}%`;
            if (metrics.demoted) {
              expect(metrics.headerPos, `${label} demoted header`).toBe("static");
              expect(metrics.scrollPaddingTop, `${label} demoted scrollPaddingTop`).toBe(0);
              expect(metrics.scrollPaddingBottom, `${label} demoted scrollPaddingBottom`).toBe(0);
            } else {
              expect(
                metrics.toastBottom,
                `${label} toast anchored above mobile nav`,
              ).toBeLessThanOrEqual(height - metrics.mobileNavHeight - 8);
              expect(
                metrics.toastTop,
                `${label} toast stays below live header`,
              ).toBeGreaterThanOrEqual(metrics.headerBottom + 8);
              expect(metrics.toastRightGap, `${label} toast sits at the right edge`).toBeLessThanOrEqual(32);
              expect(
                metrics.scrollPaddingTop,
                `${label} scrollPaddingTop clears header`,
              ).toBeGreaterThanOrEqual(metrics.headerBottom + 12);
              expect(
                metrics.scrollPaddingBottom,
                `${label} scrollPaddingBottom clears mobile nav + active toast`,
              ).toBeGreaterThanOrEqual(height - metrics.toastTop + 12);
              if (fontPct === 100 && width >= 375) {
                expect(metrics.toastHeight, `${label} toast stays compact`).toBeLessThanOrEqual(90);
              }
            }
          }

          // 5. Verify 320x568 at 200% text size demotes oversized sticky chrome to static flow and zeroes scroll-padding
          await cdp.send("Emulation.setDeviceMetricsOverride", {
            width: 320,
            height: 568,
            deviceScaleFactor: 2,
            mobile: false,
          });
          await cdp.eval(`(async () => {
            window.scrollTo(0, 0);
            document.getElementById('mode-override').textContent = 'html { font-size: 200% !important; } * { transition: none !important; animation: none !important; }';
            window.__harness.setForm(null);
            await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
          })()`);

          const demoted320 = await cdp.eval<{
            demotedAttr: string | null;
            headerPosition: string;
            navPosition: string;
            scrollPaddingTop: string;
            scrollPaddingBottom: string;
          }>(`(() => {
            const shell = document.querySelector('[data-sticky-shell]');
            const header = shell.querySelector(':scope > header');
            const nav = shell.querySelector(':scope > nav[aria-label="Mobile navigation"]');
            const rootCs = getComputedStyle(document.documentElement);
            return {
              demotedAttr: shell.getAttribute('data-sticky-demoted'),
              headerPosition: getComputedStyle(header).position,
              navPosition: getComputedStyle(nav).position,
              scrollPaddingTop: rootCs.scrollPaddingTop,
              scrollPaddingBottom: rootCs.scrollPaddingBottom,
            };
          })()`);
          expect(demoted320).toEqual({
            demotedAttr: "true",
            headerPosition: "static",
            navPosition: "static",
            scrollPaddingTop: "0px",
            scrollPaddingBottom: "0px",
          });

          // 3. Verify Escape overlay precedence (openReadMenuId, PopoverDialog, ModalDialog, <select>) and focus-preserving toast dismissal
          await cdp.send("Emulation.setDeviceMetricsOverride", {
            width: 1280,
            height: 800,
            deviceScaleFactor: 2,
            mobile: false,
          });
          await cdp.eval(`(() => {
            document.getElementById('mode-override').textContent = '';
            window.scrollTo(0, 0);
            window.__harness.setForm({
              id: 101,
              undo_id: 902,
              message: 'Saved The Long Way to a Small, Angry Planet.',
            });
            window.__harness.setForm({
              message: 'Librarr connection settings saved.',
            });
            document
              .querySelectorAll('[data-sticky-toast-stack] [role="group"]')
              .forEach((group) =>
                group.dispatchEvent(new PointerEvent('pointerenter', { bubbles: true })),
              );
            window.dispatchEvent(new Event('resize'));
          })()`);
          await new Promise((r) => setTimeout(r, 30));

          // Both undoBanner and transientNotice are active inside [data-sticky-toast-stack]
          expect(
            await cdp.eval<number>(
              "document.querySelectorAll('[data-sticky-toast-stack] [role=\"group\"]:not([inert])').length",
            ),
          ).toBe(2);

          // 3a. openReadMenuId takes precedence over toast dismissal
          await cdp.eval(`document.querySelector('button[aria-controls="read-menu-panel-101"]').click()`);
          expect(
            await cdp.eval<string>(
              "document.querySelector('button[aria-controls=\"read-menu-panel-101\"]').getAttribute('aria-expanded')",
            ),
          ).toBe("true");
          await pressKey("Escape");
          await new Promise((r) => setTimeout(r, 25));
          expect(
            await cdp.eval<string>(
              "document.querySelector('button[aria-controls=\"read-menu-panel-101\"]').getAttribute('aria-expanded')",
            ),
          ).toBe("false");
          expect(
            await cdp.eval<number>(
              "document.querySelectorAll('[data-sticky-toast-stack] [role=\"group\"]:not([inert])').length",
            ),
          ).toBe(2);

          // 3b. PopoverDialog takes precedence over toast dismissal
          await cdp.eval(`document.querySelector('button[aria-label="Open profile menu"]').click()`);
          expect(
            await cdp.eval<boolean>(
              "Boolean(document.querySelector('[data-popover-root][data-popover-open=\"true\"]'))",
            ),
          ).toBe(true);
          await pressKey("Escape");
          await new Promise((r) => setTimeout(r, 25));
          expect(
            await cdp.eval<boolean>(
              "Boolean(document.querySelector('[data-popover-root][data-popover-open=\"true\"]'))",
            ),
          ).toBe(false);
          expect(
            await cdp.eval<number>(
              "document.querySelectorAll('[data-sticky-toast-stack] [role=\"group\"]:not([inert])').length",
            ),
          ).toBe(2);

          // 3c. ModalDialog takes precedence over toast dismissal
          await cdp.eval(`(async () => {
            document.querySelector('button[aria-controls="read-menu-panel-101"]').click();
            await new Promise((r) => setTimeout(r, 20));
            document.querySelector('#read-menu-panel-101 button[aria-label^="Mark Read:"]').click();
            for (let i = 0; i < 30 && !document.querySelector('dialog[open]'); i++) {
              await new Promise((r) => setTimeout(r, 20));
            }
          })()`);
          expect(
            await cdp.eval<boolean>("Boolean(document.querySelector('dialog[open]'))"),
          ).toBe(true);
          await pressKey("Escape");
          await new Promise((r) => setTimeout(r, 35));
          expect(
            await cdp.eval<boolean>("Boolean(document.querySelector('dialog[open]'))"),
          ).toBe(false);
          expect(
            await cdp.eval<number>(
              "document.querySelectorAll('[data-sticky-toast-stack] [role=\"group\"]:not([inert])').length",
            ),
          ).toBe(2);

          await cdp.eval(`(async () => {
            document.querySelector('[aria-controls="discover-filters"]').click();
            for (let i = 0; i < 30 && !document.querySelector('#discover-filters select').offsetHeight; i++) {
              await new Promise((resolve) => requestAnimationFrame(resolve));
            }
          })()`);
          // 3d. Focused native <select> yields Escape without dismissing toasts
          await cdp.eval(`(() => {
            const selectEl = document.querySelector('#main-content select');
            selectEl.focus();
          })()`);
          await pressKey("Escape");
          await new Promise((r) => setTimeout(r, 25));
          expect(
            await cdp.eval<number>(
              "document.querySelectorAll('[data-sticky-toast-stack] [role=\"group\"]:not([inert])').length",
            ),
          ).toBe(2);

          // 3e. Escape from a standard button in #main-content dismisses BOTH undoBanner & transientNotice without moving focus
          const beforeFocusLabel = await cdp.eval<string>(`(() => {
            const btn = document.querySelector('#main-content button[aria-label^="Pass on "]');
            btn.focus();
            return document.activeElement?.getAttribute('aria-label') ?? '';
          })()`);
          expect(beforeFocusLabel.startsWith("Pass on ")).toBe(true);
          await pressKey("Escape");
          await new Promise((r) => setTimeout(r, 220));
          const afterEscape = await cdp.eval<{
            toastStackPresent: boolean;
            activeLabel: string;
          }>(`(() => ({
            toastStackPresent: Boolean(document.querySelector('[data-sticky-toast-stack]')),
            activeLabel: document.activeElement?.getAttribute('aria-label') ?? '',
          }))()`);
          expect(afterEscape).toEqual({
            toastStackPresent: false,
            activeLabel: beforeFocusLabel,
          });

          // 4. Client-side view switch clears stale undoBanner
          await cdp.eval(`(() => {
            window.__harness.setForm({
              id: 101,
              undo_id: 903,
              message: 'Moved book from Discover.',
            });
          })()`);
          expect(
            await cdp.eval<boolean>("Boolean(document.querySelector('[data-sticky-toast-stack]'))"),
          ).toBe(true);
          await cdp.eval(`(() => {
            const savedNavBtn = Array.from(document.querySelectorAll('nav[aria-label="Primary navigation"] button'))
              .find((b) => (b.textContent || '').includes('Shortlist') || (b.textContent || '').includes('Saved'));
            savedNavBtn.click();
          })()`);
          await new Promise((r) => setTimeout(r, 220));
          expect(
            await cdp.eval<boolean>("Boolean(document.querySelector('[data-sticky-toast-stack]'))"),
          ).toBe(false);

          // 6. Tab and Shift+Tab sweeps across all 5 reader views from 100% to 200% text size record 0 completely hidden controls
          const sweepViews = [
            { view: "discover", navMatch: "Discover" },
            { view: "saved", navMatch: "Saved" },
            { view: "decisions", navMatch: "History" },
            { view: "sources", navMatch: "Sources" },
            { view: "settings", navMatch: "Settings" },
          ] as const;

          const runFocusSweep = async (label: string) => {
            const count = await cdp.eval<number>(`(() => {
              const focusable = Array.from(
                document.querySelectorAll(
                  'a[href], button:not(:disabled), input:not(:disabled):not([type="hidden"]), select:not(:disabled), textarea:not(:disabled), summary, [tabindex]:not([tabindex="-1"])',
                ),
              ).filter((el) => {
                if (el.closest('[hidden]') || el.closest('dialog:not([open])')) return false;
                const cs = getComputedStyle(el);
                if (cs.display === 'none' || cs.visibility === 'hidden') return false;
                if (el.classList.contains('sr-only')) return true;
                return el.getClientRects().length > 0;
              });
              return focusable.length;
            })()`);

            const checkActiveNotCompletelyHidden = async (dir: string, step: number) => {
              const hidden = await cdp.eval<string | null>(`(async () => {
                const evaluateActive = () => {
                  const active = document.activeElement;
                  if (!active || active === document.body || active === document.documentElement) {
                    return null;
                  }
                  const visual =
                    active.classList.contains('sr-only') && active.closest('label')
                      ? active.closest('label')
                      : active;
                  const rect = visual.getBoundingClientRect();
                  if (rect.width <= 0 || rect.height <= 0) return null;

                  const vw = window.innerWidth;
                  const vh = window.innerHeight;
                  const clampedLeft = Math.max(1, Math.min(vw - 2, rect.left + 2));
                  const clampedRight = Math.max(1, Math.min(vw - 2, rect.right - 2));
                  const clampedTop = Math.max(1, Math.min(vh - 2, rect.top + 2));
                  const clampedBottom = Math.max(1, Math.min(vh - 2, rect.bottom - 2));
                  const cx = Math.max(1, Math.min(vw - 2, (rect.left + rect.right) / 2));
                  const cy = Math.max(1, Math.min(vh - 2, (rect.top + rect.bottom) / 2));

                  if (rect.bottom <= 0 || rect.top >= vh || rect.right <= 0 || rect.left >= vw) {
                    const rootCs = getComputedStyle(document.documentElement);
                    const shell = document.querySelector('[data-sticky-shell]');
                    return (
                      'offscreen:' +
                      (active.getAttribute('aria-label') || active.textContent || active.tagName).trim().slice(0, 60) +
                      ' [rect=' + Math.round(rect.top) + '..' + Math.round(rect.bottom) +
                      ' vh=' + vh + ' scrollY=' + Math.round(window.scrollY) +
                      ' spTop=' + rootCs.scrollPaddingTop +
                      ' demoted=' + shell?.getAttribute('data-sticky-demoted') + ']'
                    );
                  }

                  const pts = [
                    [cx, cy],
                    [clampedLeft, clampedTop],
                    [clampedRight, clampedTop],
                    [clampedLeft, clampedBottom],
                    [clampedRight, clampedBottom],
                  ];
                  const labelAnc = visual.closest('label');
                  for (const [px, py] of pts) {
                    if (px < rect.left - 1 || px > rect.right + 1 || py < rect.top - 1 || py > rect.bottom + 1) {
                      continue;
                    }
                    const topEl = document.elementFromPoint(px, py);
                    if (!topEl) continue;
                    if (
                      topEl === visual ||
                      visual.contains(topEl) ||
                      topEl.contains(visual) ||
                      (labelAnc && labelAnc.contains(topEl))
                    ) {
                      return null;
                    }
                  }
                  const topCenter = document.elementFromPoint(cx, cy);
                  const rootCs = getComputedStyle(document.documentElement);
                  const shell = document.querySelector('[data-sticky-shell]');
                  const hdr = shell?.querySelector(':scope > header')?.getBoundingClientRect();
                  return (
                    'obscured:' +
                    (active.getAttribute('aria-label') || active.textContent || active.tagName)
                      .trim()
                      .replace(/\\s+/g, ' ')
                      .slice(0, 50) +
                    ' by ' +
                    (topCenter ? topCenter.tagName + '.' + (topCenter.className || '').toString().slice(0, 40) : 'none') +
                    ' [rect=' + Math.round(rect.top) + '..' + Math.round(rect.bottom) +
                    ' hdrBottom=' + Math.round(hdr?.bottom ?? -1) +
                    ' scrollY=' + Math.round(window.scrollY) +
                    ' spTop=' + rootCs.scrollPaddingTop +
                    ' spBot=' + rootCs.scrollPaddingBottom +
                    ' demoted=' + shell?.getAttribute('data-sticky-demoted') + ']'
                  );
                };

                let problem = evaluateActive();
                for (let retry = 0; problem && retry < 6; retry++) {
                  await new Promise((r) => requestAnimationFrame(r));
                  problem = evaluateActive();
                }
                return problem;
              })()`);
              if (hidden) {
                throw new Error(`${label} [${dir} step ${step}] ${hidden}`);
              }
            };

            await cdp.eval(`(async () => {
              document.body.tabIndex = -1;
              document.body.focus({ preventScroll: true });
              document.body.removeAttribute('tabindex');
              window.scrollTo(0, 0);
              await new Promise((r) => requestAnimationFrame(r));
            })()`);
            const steps = Math.min(count + 2, 60);
            for (let step = 0; step < steps; step++) {
              await pressKey("Tab");
              await checkActiveNotCompletelyHidden("Tab", step);
            }
            for (let step = 0; step < steps; step++) {
              await pressKey("Tab", { shift: true });
              await checkActiveNotCompletelyHidden("Shift+Tab", step);
            }
          };

          const sweepConfigs = [
            { width: 375, height: 812, fontPct: 100, withToast: true },
            { width: 375, height: 812, fontPct: 200, withToast: true },
            { width: 320, height: 568, fontPct: 200, withToast: false },
            { width: 1280, height: 800, fontPct: 200, withToast: true },
          ];

          for (const cfg of sweepConfigs) {
            await cdp.send("Emulation.setDeviceMetricsOverride", {
              width: cfg.width,
              height: cfg.height,
              deviceScaleFactor: 2,
              mobile: false,
            });
            await cdp.eval(`(async () => {
              document.getElementById('mode-override').textContent = ${JSON.stringify(
                `${cfg.fontPct === 100 ? "" : `html { font-size: ${cfg.fontPct}% !important; } `}* { transition: none !important; animation: none !important; }`,
              )};
              await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
            })()`);

            for (const { view, navMatch } of sweepViews) {
              await cdp.eval(`(() => {
                const mobileBtn = Array.from(document.querySelectorAll('nav[aria-label="Mobile navigation"] button'))
                  .find((b) => (b.textContent || '').includes(${JSON.stringify(navMatch)}));
                const desktopBtn = Array.from(document.querySelectorAll('nav[aria-label="Primary navigation"] button'))
                  .find((b) => (b.textContent || '').includes(${JSON.stringify(
                    navMatch === "Saved" ? "Shortlist" : navMatch,
                  )}) || (b.textContent || '').includes(${JSON.stringify(navMatch)}));
                const target = ${cfg.width < 768 ? "mobileBtn" : "desktopBtn"};
                target.click();
              })()`);
              if (cfg.withToast) {
                const immediateDemoted = await cdp.eval<string | null>(`(() => {
                  window.__harness.setForm({
                    message: 'Active notification during focus sweep (${view}).',
                  });
                  document
                    .querySelectorAll('[data-sticky-toast-stack] [role="group"]')
                    .forEach((group) =>
                      group.dispatchEvent(new PointerEvent('pointerenter', { bubbles: true })),
                    );
                  return document.querySelector('[data-sticky-shell]')?.getAttribute('data-sticky-demoted') ?? null;
                })()`);
                if (cfg.width === 1280 && cfg.height === 800) {
                  expect(
                    immediateDemoted,
                    `1280x800@${cfg.fontPct}%:${view} toast replacement must not falsely demote sticky shell`,
                  ).toBeNull();
                }
              } else {
                await cdp.eval(`window.__harness.setForm(null)`);
              }
              await cdp.eval(`(async () => {
                const deadline = performance.now() + 1200;
                while (performance.now() < deadline) {
                  const views = document.querySelectorAll('[data-view]').length;
                  const viewLoading = Boolean(
                    document.querySelector(
                      '[data-view="sources"] > [aria-busy="true"], [data-view="settings"] > [aria-busy="true"]',
                    ),
                  );
                  const headerLeaving = Boolean(document.querySelector('[data-sticky-shell] > header [inert]'));
                  const toastLeaving = Boolean(document.querySelector('[data-sticky-toast-stack] [inert]'));
                  if (views <= 1 && !viewLoading && !headerLeaving && !toastLeaving) break;
                  await new Promise((r) => requestAnimationFrame(r));
                }
                await new Promise((r) => requestAnimationFrame(r));
              })()`);
              await runFocusSweep(`${cfg.width}x${cfg.height}@${cfg.fontPct}%:${view}`);
            }
          }
        });
      });
    },
    90_000,
  );

  it(
    "verifies single-owner ResizeObserver teardown, 320x256 reflow with visible toasts, focus jumps with a toast visible, and prefers-reduced-motion preferences in Chromium",
    async () => {
      const chromeBinary = resolveChromeBinary();
      const assets = await buildRealComponentHarness();
      const baseHomeData = createHomeFixtureData();
      const homeData = {
        ...baseHomeData,
        backupStatus: null,
        digestReview: { requested: false, ids: [], books: [] },
        profile: {
          ...baseHomeData.profile,
          librar_url: "",
          librar_connected: 0,
          librarr_url: "",
          librarr_api_key_set: false,
        },
      };

      await withHarnessServer(assets, async (baseUrl) => {
        await withHeadlessChrome(
          chromeBinary,
          async (cdp) => {
            const pressKey = async (
              key: "Tab" | "Escape",
              { shift = false }: { shift?: boolean } = {},
            ) => {
              const vk = key === "Tab" ? 9 : 27;
              const modifiers = shift ? 8 : 0;
              await cdp.send("Input.dispatchKeyEvent", {
                type: "keyDown",
                key,
                code: key,
                windowsVirtualKeyCode: vk,
                nativeVirtualKeyCode: vk,
                modifiers,
              });
              await cdp.send("Input.dispatchKeyEvent", {
                type: "keyUp",
                key,
                code: key,
                windowsVirtualKeyCode: vk,
                nativeVirtualKeyCode: vk,
                modifiers,
              });
            };

            // Instrument ResizeObserver before page scripts load to audit single-owner observation & teardown
            await cdp.send("Page.addScriptToEvaluateOnNewDocument", {
              source: `(() => {
                const NativeRO = window.ResizeObserver;
                const records = [];
                window.__roAudit = records;
                window.ResizeObserver = class AuditedResizeObserver extends NativeRO {
                  constructor(cb) {
                    super(cb);
                    this.__rec = {
                      observedTags: [],
                      unobservedTags: [],
                      activeCount: 0,
                      disconnected: false,
                    };
                    records.push(this.__rec);
                  }
                  observe(target, opts) {
                    const tag =
                      target.getAttribute?.('data-sticky-toast-stack') !== null && target.hasAttribute?.('data-sticky-toast-stack')
                        ? 'toast-stack'
                        : target.id || target.getAttribute?.('aria-label') || target.tagName;
                    this.__rec.observedTags.push(tag);
                    this.__rec.activeCount += 1;
                    return super.observe(target, opts);
                  }
                  unobserve(target) {
                    const tag =
                      target.hasAttribute?.('data-sticky-toast-stack')
                        ? 'toast-stack'
                        : target.id || target.getAttribute?.('aria-label') || target.tagName;
                    this.__rec.unobservedTags.push(tag);
                    this.__rec.activeCount = Math.max(0, this.__rec.activeCount - 1);
                    return super.unobserve(target);
                  }
                  disconnect() {
                    this.__rec.activeCount = 0;
                    this.__rec.disconnected = true;
                    return super.disconnect();
                  }
                };
              })()`,
            });

            await cdp.send("Emulation.setDeviceMetricsOverride", {
              width: 390,
              height: 844,
              deviceScaleFactor: 2,
              mobile: false,
            });
            await cdp.send("Page.navigate", { url: baseUrl });

            for (let attempt = 0; attempt < 300; attempt++) {
              const ready = await cdp.eval<boolean>(
                "typeof window.__harness?.mountRoute === 'function'",
              );
              if (ready) break;
              await new Promise((r) => setTimeout(r, 50));
            }

            // 1. Genuine prefers-reduced-motion: reduce + focus jumps with a visible toast (including delayed /api/backups expansion)
            await cdp.send("Emulation.setEmulatedMedia", {
              features: [{ name: "prefers-reduced-motion", value: "reduce" }],
            });
            await cdp.eval(
              `window.__harness.mountRoute('home', { data: ${JSON.stringify(homeData)}, form: null }, { href: '${baseUrl}/?view=saved' })`,
            );
            await cdp.eval(`(() => {
              document.getElementById('mode-override').textContent = '';
              window.__harness.setForm({
                message: 'Persistent connection notice while navigating Settings.',
                error: true,
              });
              document
                .querySelectorAll('[data-sticky-toast-stack] [role="group"]')
                .forEach((group) =>
                  group.dispatchEvent(new PointerEvent('pointerenter', { bubbles: true })),
                );
            })()`);

            const reducedMotionCheck = await cdp.eval<{
              mediaMatches: boolean;
              rootScrollBehavior: string;
              leavingInertCountAfterReplace: number;
            }>(`(async () => {
              window.__harness.setForm({
                message: 'Updated persistent notice with zero fly transition.',
                error: true,
              });
              document
                .querySelectorAll('[data-sticky-toast-stack] [role="group"]')
                .forEach((group) =>
                  group.dispatchEvent(new PointerEvent('pointerenter', { bubbles: true })),
                );
              await new Promise((r) => requestAnimationFrame(r));
              return {
                mediaMatches: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
                rootScrollBehavior: getComputedStyle(document.documentElement).scrollBehavior,
                leavingInertCountAfterReplace: document.querySelectorAll('[data-sticky-toast-stack] [inert]').length,
              };
            })()`);
            expect(reducedMotionCheck).toEqual({
              mediaMatches: true,
              rootScrollBehavior: "auto",
              leavingInertCountAfterReplace: 0,
            });

            // Click "Set up Librarr" on Shortlist with toast visible: jumps instantly under reduced-motion and stays clear after /api/backups expands
            const librarrJump = await cdp.eval<{
              immediateActiveId: string;
              immediateHeadingTop: number;
              immediateHeaderBottom: number;
              immediateHeadingBottom: number;
              immediateToastTop: number;
              backupExpanded: boolean;
              settledHeadingTop: number;
              settledHeaderBottom: number;
              settledHeadingBottom: number;
              settledToastTop: number;
            }>(`(async () => {
              document.querySelector('[data-card-action="details"]').click();
              for (let i = 0; i < 100 && !document.querySelector('[data-book-details]'); i++) {
                await new Promise((r) => setTimeout(r, 20));
              }
              const setupBtn = Array.from(document.querySelectorAll('#main-content button')).find(
                (b) => (b.textContent || '').includes('Set up Librarr'),
              );
              setupBtn.click();
              for (let i = 0; i < 40 && !document.getElementById('librarr-settings'); i++) {
                await new Promise((r) => requestAnimationFrame(r));
              }
              await new Promise((r) => requestAnimationFrame(r));
              const immediateHeading = document.querySelector('#librarr-settings h2');
              const immediateToast = document.querySelector('[data-sticky-toast-stack]');
              const immediateActiveId = document.activeElement?.id ?? '';
              const immediateHeadingTop = immediateHeading.getBoundingClientRect().top;
              const immediateHeaderBottom = document.querySelector('header').getBoundingClientRect().bottom;
              const immediateHeadingBottom = immediateHeading.getBoundingClientRect().bottom;
              const immediateToastTop = immediateToast.getBoundingClientRect().top;

              for (let i = 0; i < 40; i++) {
                if (document.querySelector('select[name="backupId"]')) break;
                await new Promise((r) => setTimeout(r, 15));
              }
              await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
              const settledHeading = document.querySelector('#librarr-settings h2');
              const settledToast = document.querySelector('[data-sticky-toast-stack]');
              return {
                immediateActiveId,
                immediateHeadingTop,
                immediateHeaderBottom,
                immediateHeadingBottom,
                immediateToastTop,
                backupExpanded: Boolean(document.querySelector('select[name="backupId"]')),
                settledHeadingTop: settledHeading.getBoundingClientRect().top,
                settledHeaderBottom: document.querySelector('header').getBoundingClientRect().bottom,
                settledHeadingBottom: settledHeading.getBoundingClientRect().bottom,
                settledToastTop: settledToast.getBoundingClientRect().top,
              };
            })()`);
            expect(librarrJump.immediateActiveId).toBe("librarr-settings");
            expect(librarrJump.immediateHeaderBottom).toBeGreaterThan(0);
            expect(librarrJump.immediateHeadingTop).toBeGreaterThanOrEqual(
              librarrJump.immediateHeaderBottom,
            );
            expect(librarrJump.immediateHeadingBottom).toBeLessThanOrEqual(
              librarrJump.immediateToastTop,
            );
            expect(librarrJump.backupExpanded).toBe(true);
            expect(librarrJump.settledHeaderBottom).toBeGreaterThan(0);
            expect(librarrJump.settledHeadingTop).toBeGreaterThanOrEqual(
              librarrJump.settledHeaderBottom,
            );
            expect(librarrJump.settledHeadingBottom).toBeLessThanOrEqual(
              librarrJump.settledToastTop,
            );

            // Programmatic focus({ preventScroll: true }) jumps on Discover with a visible toast clear both the toast and mobile bottom nav
            const programmaticFocusJumps = await cdp.eval<{
              afterToastJumpBottom: number;
              toastTop: number;
              afterBottomJumpBottom: number;
              navTop: number;
            }>(`(async () => {
              const discoverNav = Array.from(
                document.querySelectorAll('nav[aria-label="Mobile navigation"] button'),
              ).find((b) => (b.textContent || '').includes('Discover'));
              discoverNav.click();
              await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
              window.__harness.setForm({
                id: 101,
                undo_id: 950,
                message: 'Shortlisted book while testing focus jumps.',
              });
              await new Promise((r) => requestAnimationFrame(r));

              const passBtn = document.querySelector('#main-content button[aria-label^="Pass on "]');
              const toast = document.querySelector('[data-sticky-toast-stack]');
              const nav = document.querySelector('nav[aria-label="Mobile navigation"]');

              // Scroll so passBtn sits tucked behind the visible toast stack, then focus({ preventScroll: true })
              const initialRect = passBtn.getBoundingClientRect();
              const toastRect = toast.getBoundingClientRect();
              window.scrollBy(0, Math.round(initialRect.top - (toastRect.top + 8)));
              if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
              passBtn.focus({ preventScroll: true });
              await new Promise((r) => requestAnimationFrame(r));
              const afterToastJumpBottom = passBtn.getBoundingClientRect().bottom;
              const toastTop = toast.getBoundingClientRect().top;

              // Position passBtn tucked behind mobile bottom <nav>, then blur + focus({ preventScroll: true })
              const currentRect = passBtn.getBoundingClientRect();
              const navRect = nav.getBoundingClientRect();
              const scrollUpNeeded = (navRect.top + 10) - currentRect.top;
              window.scrollTo(0, Math.max(0, Math.round(window.scrollY - scrollUpNeeded)));
              if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
              passBtn.focus({ preventScroll: true });
              await new Promise((r) => requestAnimationFrame(r));

              return {
                afterToastJumpBottom,
                toastTop,
                afterBottomJumpBottom: passBtn.getBoundingClientRect().bottom,
                navTop: nav.getBoundingClientRect().top,
              };
            })()`);
            expect(programmaticFocusJumps.afterToastJumpBottom).toBeLessThanOrEqual(
              programmaticFocusJumps.toastTop + 0.5,
            );
            expect(programmaticFocusJumps.afterBottomJumpBottom).toBeLessThanOrEqual(
              programmaticFocusJumps.navTop + 0.5,
            );

            // 2. Verify single-owner ResizeObserver reuse when opening compact ThemePicker + toast unobserve on dismiss
            const observerBeforePicker = await cdp.eval<number>(
              "window.__roAudit.filter((r) => r.observedTags.includes('HEADER')).length",
            );
            expect(observerBeforePicker).toBe(1);
            await cdp.eval(`(() => {
              document.querySelector('button[aria-label="Open profile menu"]').click();
              document.querySelector('#profile-menu-panel button[aria-label="Choose appearance"]').click();
            })()`);
            await new Promise((r) => setTimeout(r, 25));
            const observerDuringPicker = await cdp.eval<number>(
              "window.__roAudit.filter((r) => r.observedTags.includes('HEADER')).length",
            );
            expect(observerDuringPicker).toBe(1);
            await cdp.eval(`(() => {
              document.querySelector('button[aria-label="Close appearance picker"]').click();
              document.querySelector('button[aria-label="Open profile menu"]').click();
            })()`);

            // 3. 320x256 WCAG 1.4.10 reflow with BOTH undoBanner & transientNotice visible
            await cdp.send("Emulation.setDeviceMetricsOverride", {
              width: 320,
              height: 256,
              deviceScaleFactor: 2,
              mobile: false,
            });
            await cdp.eval(`(async () => {
              window.scrollTo(0, 0);
              window.__harness.setForm({
                id: 101,
                undo_id: 951,
                message: 'Saved https://books.example.org/extremely-long-unbroken-reflow-check-segment-2026 to shortlist.',
              });
              window.__harness.setForm({
                message: 'Feed sync warning for https://feeds.example.org/very-long-unbroken-endpoint-path-320x256.',
                error: true,
              });
              document
                .querySelectorAll('[data-sticky-toast-stack] [role="group"]')
                .forEach((group) =>
                  group.dispatchEvent(new PointerEvent('pointerenter', { bubbles: true })),
                );
              await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
            })()`);

            const reflow320x256 = await cdp.eval<{
              demoted: string | null;
              headerPos: string;
              navPos: string;
              toastPos: string;
              mainOverflowY: string;
              scrollPaddingTop: string;
              scrollPaddingBottom: string;
              docScrollWidth: number;
              toastCardsRendered: number;
            }>(`(() => {
              const shell = document.querySelector('[data-sticky-shell]');
              const header = shell.querySelector(':scope > header');
              const main = shell.querySelector('#main-content');
              const nav = shell.querySelector(':scope > nav[aria-label="Mobile navigation"]');
              const toast = shell.querySelector('[data-sticky-toast-stack]');
              const rootCs = getComputedStyle(document.documentElement);
              return {
                demoted: shell.getAttribute('data-sticky-demoted'),
                headerPos: getComputedStyle(header).position,
                navPos: getComputedStyle(nav).position,
                toastPos: getComputedStyle(toast).position,
                mainOverflowY: getComputedStyle(main).overflowY,
                scrollPaddingTop: rootCs.scrollPaddingTop,
                scrollPaddingBottom: rootCs.scrollPaddingBottom,
                docScrollWidth: document.documentElement.scrollWidth,
                toastCardsRendered: toast.querySelectorAll('[role="group"]').length,
              };
            })()`);
            expect(reflow320x256.demoted).toBe("true");
            expect(reflow320x256.headerPos).toBe("static");
            expect(reflow320x256.navPos).toBe("static");
            expect(reflow320x256.toastPos).toBe("static");
            expect(reflow320x256.mainOverflowY).toBe("visible");
            expect(reflow320x256.scrollPaddingTop).toBe("0px");
            expect(reflow320x256.scrollPaddingBottom).toBe("0px");
            expect(reflow320x256.docScrollWidth).toBeLessThanOrEqual(320);
            expect(reflow320x256.toastCardsRendered).toBe(2);

            // Tab & Shift+Tab across 320x256 with active toast stack visible leaves 0 controls obscured or offscreen
            await cdp.eval(`(() => {
              document.body.tabIndex = -1;
              document.body.focus({ preventScroll: true });
              document.body.removeAttribute('tabindex');
              window.scrollTo(0, 0);
            })()`);
            for (const shift of [false, true]) {
              for (let step = 0; step < 24; step++) {
                await pressKey("Tab", { shift });
                const issue = await cdp.eval<string | null>(`(() => {
                  const active = document.activeElement;
                  if (!active || active === document.body || active === document.documentElement) return null;
                  const visual = active.classList.contains('sr-only') && active.closest('label') ? active.closest('label') : active;
                  const rect = visual.getBoundingClientRect();
                  if (rect.width <= 0 || rect.height <= 0) return null;
                  if (rect.bottom <= 0 || rect.top >= window.innerHeight) {
                    return 'offscreen:' + (active.getAttribute('aria-label') || active.textContent || active.tagName).trim().slice(0, 40);
                  }
                  const cx = Math.max(1, Math.min(window.innerWidth - 2, (rect.left + rect.right) / 2));
                  const cy = Math.max(1, Math.min(window.innerHeight - 2, (rect.top + rect.bottom) / 2));
                  const hit = document.elementFromPoint(cx, cy);
                  if (hit && (hit === visual || visual.contains(hit) || hit.contains(visual))) return null;
                  return 'obscured:' + (active.getAttribute('aria-label') || active.textContent || active.tagName).trim().slice(0, 40);
                })()`);
                expect(issue, `320x256 ${shift ? "Shift+Tab" : "Tab"} step ${step}`).toBeNull();
              }
            }

            // Dismissing toasts via Escape unobserves toast-stack while shell stays mounted
            await pressKey("Escape");
            await new Promise((r) => setTimeout(r, 30));
            const toastUnobserved = await cdp.eval<boolean>(
              "window.__roAudit.some((r) => r.observedTags.includes('HEADER') && r.unobservedTags.includes('toast-stack'))",
            );
            expect(toastUnobserved).toBe(true);

            // 4. ResizeObserver teardown on route unmount -> standalone /login leaves zero active shell observers or root vars
            await cdp.eval(
              `window.__harness.mountRoute('login', { data: { setupRequired: false, oidc: { enabled: false, providerName: '' } }, form: null }, { href: '${baseUrl}/login' })`,
            );
            await new Promise((r) => setTimeout(r, 25));
            const teardownAudit = await cdp.eval<{
              shellObserverDisconnected: boolean;
              activeObserversRemaining: number;
              rootScrollPaddingTopVar: string;
              rootScrollPaddingBottomVar: string;
              computedScrollPaddingTop: string;
            }>(`(() => {
              const shellObs = window.__roAudit.find((r) => r.observedTags.includes('HEADER'));
              const rootStyle = document.documentElement.style;
              return {
                shellObserverDisconnected: Boolean(shellObs?.disconnected),
                activeObserversRemaining: window.__roAudit.filter((r) => !r.disconnected).length,
                rootScrollPaddingTopVar: rootStyle.getPropertyValue('--sticky-shell-scroll-padding-top'),
                rootScrollPaddingBottomVar: rootStyle.getPropertyValue('--sticky-shell-scroll-padding-bottom'),
                computedScrollPaddingTop: getComputedStyle(document.documentElement).scrollPaddingTop,
              };
            })()`);
            expect(teardownAudit).toEqual({
              shellObserverDisconnected: true,
              activeObserversRemaining: 0,
              rootScrollPaddingTopVar: "",
              rootScrollPaddingBottomVar: "",
              computedScrollPaddingTop: "auto",
            });
          },
          { disableSmoothScrolling: false },
        );
      });
    },
    90_000,
  );

  it(
    "pins MarkReadModal footer with wide completion date at 1280x800, preserves single-scroll reflow at 320x256, rejects invalid dates pre-optimistically with aria-invalid, and blocks dismissal while saving",
    async () => {
      const chromeBinary = resolveChromeBinary();
      const assets = await buildRealComponentHarness();
      const homeData = {
        ...createHomeFixtureData(),
        digestReview: { requested: false, ids: [], books: [] },
      };

      await withHarnessServer(assets, async (baseUrl) => {
        await withHeadlessChrome(chromeBinary, async (cdp) => {
          await cdp.send("Emulation.setDeviceMetricsOverride", {
            width: 1280,
            height: 800,
            deviceScaleFactor: 2,
            mobile: false,
          });
          await cdp.send("Page.navigate", { url: `${baseUrl}/?view=saved` });
          for (let attempt = 0; attempt < 60; attempt++) {
            const ready = await cdp.eval<boolean>(
              "Boolean(window.__harness && typeof window.__harness.mountRoute === 'function')",
            );
            if (ready) break;
            await new Promise((r) => setTimeout(r, 50));
          }

          await cdp.eval(
            `window.__harness.mountRoute('home', { data: ${JSON.stringify(homeData)}, form: null }, { href: '${baseUrl}/?view=saved' })`,
          );

          await cdp.eval(`(() => {
            const markBtn = document.querySelector('button[aria-label^="Mark Read:"]');
            markBtn.focus();
            markBtn.click();
          })()`);

          const desktopMetrics = await cdp.eval<{
            dialogDisplay: string;
            dialogFlexDirection: string;
            dialogOverflowY: string;
            headerShrink: string;
            footerShrink: string;
            bodyOverflowY: string;
            footerVisibleWithoutOuterScroll: boolean;
            buttonsUnclipped: boolean;
            dateInputWidth: number;
            placeholderFitsWithoutClipping: boolean;
          }>(`(async () => {
            for (let i = 0; i < 40 && !document.querySelector('dialog[open][aria-labelledby="mark-read-title"]'); i++) {
              await new Promise((r) => setTimeout(r, 20));
            }
            const dialog = document.querySelector('dialog[open][aria-labelledby="mark-read-title"]');
            const [, header, form] = Array.from(dialog.children);
            const [body, footer] = Array.from(form.children);
            const dateInput = dialog.querySelector('#mark-read-date');
            const dialogCs = getComputedStyle(dialog);
            const headerCs = getComputedStyle(header);
            const footerCs = getComputedStyle(footer);
            const bodyCs = getComputedStyle(body);
            const inputCs = getComputedStyle(dateInput);

            const dr = dialog.getBoundingClientRect();
            const fr = footer.getBoundingClientRect();
            const footerBtns = Array.from(footer.querySelectorAll('button'));
            const buttonsUnclipped = footerBtns.every(
              (btn) =>
                btn.scrollWidth <= btn.clientWidth + 2 &&
                btn.getBoundingClientRect().bottom <= dr.bottom + 1.5 &&
                btn.getBoundingClientRect().top >= dr.top - 1.5,
            );

            const canvas = document.createElement('canvas');
            const ctx = canvas.getContext('2d');
            ctx.font = \`\${inputCs.fontStyle} \${inputCs.fontWeight} \${inputCs.fontSize} \${inputCs.fontFamily}\`;
            const placeholderWidth = ctx.measureText(dateInput.placeholder).width;
            const innerWidth =
              dateInput.clientWidth -
              parseFloat(inputCs.paddingLeft) -
              parseFloat(inputCs.paddingRight);

            return {
              dialogDisplay: dialogCs.display,
              dialogFlexDirection: dialogCs.flexDirection,
              dialogOverflowY: dialogCs.overflowY,
              headerShrink: headerCs.flexShrink,
              footerShrink: footerCs.flexShrink,
              bodyOverflowY: bodyCs.overflowY,
              footerVisibleWithoutOuterScroll:
                dialog.scrollTop === 0 && fr.bottom <= dr.bottom + 1.5 && fr.top >= dr.top,
              buttonsUnclipped,
              dateInputWidth: Math.round(dateInput.getBoundingClientRect().width),
              placeholderFitsWithoutClipping: placeholderWidth <= innerWidth,
            };
          })()`);

          expect(desktopMetrics).toEqual({
            dialogDisplay: "flex",
            dialogFlexDirection: "column",
            dialogOverflowY: "hidden",
            headerShrink: "0",
            footerShrink: "0",
            bodyOverflowY: "auto",
            footerVisibleWithoutOuterScroll: true,
            buttonsUnclipped: true,
            dateInputWidth: 288,
            placeholderFitsWithoutClipping: true,
          });

          // Switch to 320x256 (< 28rem height) and verify single-scroll reflow on <dialog>
          await cdp.send("Emulation.setDeviceMetricsOverride", {
            width: 320,
            height: 256,
            deviceScaleFactor: 2,
            mobile: true,
          });
          await new Promise((r) => setTimeout(r, 30));

          const reflow320x256 = await cdp.eval<{
            dialogOverflowY: string;
            bodyOverflowY: string;
            nestedScrollCount: number;
            horizontallyClippedControls: number;
            submitReachableOnScroll: boolean;
          }>(`(() => {
            const dialog = document.querySelector('dialog[open][aria-labelledby="mark-read-title"]');
            const [, , form] = Array.from(dialog.children);
            const [body] = Array.from(form.children);
            const nestedScrollCount = Array.from(dialog.querySelectorAll('*')).filter((el) => {
              if (el.tagName === 'TEXTAREA') return false;
              const oy = getComputedStyle(el).overflowY;
              return oy === 'auto' || oy === 'scroll';
            }).length;
            const controls = Array.from(
              dialog.querySelectorAll('button, input:not([type="hidden"]), select, textarea'),
            );
            const horizontallyClippedControls = controls.filter((el) => {
              const r = el.getBoundingClientRect();
              return r.width > 0 && (r.left < -0.5 || r.right > 320.5);
            }).length;
            dialog.scrollTop = dialog.scrollHeight;
            const submitRect = dialog.querySelector('button[type="submit"]').getBoundingClientRect();
            const submitReachableOnScroll =
              submitRect.top >= 0 && submitRect.bottom <= window.innerHeight + 1;
            dialog.scrollTop = 0;
            return {
              dialogOverflowY: getComputedStyle(dialog).overflowY,
              bodyOverflowY: getComputedStyle(body).overflowY,
              nestedScrollCount,
              horizontallyClippedControls,
              submitReachableOnScroll,
            };
          })()`);

          expect(reflow320x256).toEqual({
            dialogOverflowY: "auto",
            bodyOverflowY: "visible",
            nestedScrollCount: 0,
            horizontallyClippedControls: 0,
            submitReachableOnScroll: true,
          });

          // Return to 1280x800 and verify pre-optimistic date rejection, aria-invalid reset on input, and pending close guards
          await cdp.send("Emulation.setDeviceMetricsOverride", {
            width: 1280,
            height: 800,
            deviceScaleFactor: 2,
            mobile: false,
          });

          const interactionAudit = await cdp.eval<{
            cardCountBefore: number;
            cardCountAfterInvalidDate: number;
            pendingTriggeredOnInvalid: boolean;
            invalidAriaInvalid: string | null;
            invalidAriaDescribedby: string | null;
            invalidAlertId: string | null;
            invalidAlertText: string;
            afterEditAriaInvalid: string | null;
            afterEditAriaDescribedby: string | null;
            afterEditAlertPresent: boolean;
            pendingActiveElementId: string | null;
            pendingDateReadOnly: boolean;
            pendingSubmitAriaDisabled: string | null;
            pendingCloseDisabled: boolean;
            pendingCancelDisabled: boolean;
            pendingToggleDisabled: boolean;
            pendingClearDisabled: boolean;
            pendingStarDisabled: boolean;
            stillOpenAfterEscapeAndBackdropAndButtons: boolean;
            after503AriaInvalid: string | null;
            after503AlertText: string;
            closedAfterSuccess: boolean;
          }>(`(async () => {
            window.__lastEnhanceResultHandler = null;
            const dialog = document.querySelector('dialog[open][aria-labelledby="mark-read-title"]');
            const form = dialog.querySelector('form');
            const dateInput = dialog.querySelector('#mark-read-date');
            const submitBtn = dialog.querySelector('button[type="submit"]');
            const closeBtn = dialog.querySelector('button[aria-label="Close Mark Read dialog"]');
            const cancelBtn = Array.from(dialog.querySelectorAll('button[type="button"]')).find(
              (b) => (b.textContent || '').trim() === 'Not yet',
            );

            const cardCountBefore = document.querySelectorAll('[data-book-card]').length;

            // 1. Submit invalid future date -> cancels before setPending or startOptimistic
            dateInput.focus();
            dateInput.value = '2999-01-01';
            dateInput.dispatchEvent(new Event('input', { bubbles: true }));
            await new Promise((r) => setTimeout(r, 15));
            form.requestSubmit(submitBtn);
            await new Promise((r) => setTimeout(r, 20));

            const cardCountAfterInvalidDate = document.querySelectorAll('[data-book-card]').length;
            const pendingTriggeredOnInvalid = window.__lastEnhanceResultHandler !== null;
            const invalidAlert = dialog.querySelector('#mark-read-date-error[role="alert"]');
            const invalidAriaInvalid = dateInput.getAttribute('aria-invalid');
            const invalidAriaDescribedby = dateInput.getAttribute('aria-describedby');
            const invalidAlertId = invalidAlert ? invalidAlert.id : null;
            const invalidAlertText = invalidAlert ? (invalidAlert.textContent || '').trim() : '';

            // 2. Edit input -> clears stale date error and resets aria-invalid immediately
            dateInput.value = '2024-05';
            dateInput.dispatchEvent(new Event('input', { bubbles: true }));
            await new Promise((r) => setTimeout(r, 20));

            const afterEditAriaInvalid = dateInput.getAttribute('aria-invalid');
            const afterEditAriaDescribedby = dateInput.getAttribute('aria-describedby');
            const afterEditAlertPresent = Boolean(dialog.querySelector('#mark-read-error'));

            // 3. Submit valid date from focused #mark-read-date -> enters pending state and blocks dismissal
            dateInput.focus();
            form.requestSubmit(submitBtn);
            await new Promise((r) => setTimeout(r, 20));

            const pendingActiveElementId = document.activeElement ? document.activeElement.id : null;
            const pendingDateReadOnly = dateInput.readOnly;
            const pendingSubmitAriaDisabled = submitBtn.getAttribute('aria-disabled');
            const pendingCloseDisabled = closeBtn.getAttribute('aria-disabled') === 'true';
            const pendingCancelDisabled = cancelBtn.getAttribute('aria-disabled') === 'true';
            const toggleBtns = Array.from(
              dialog.querySelectorAll('[role="group"][aria-label="When did you read this book?"] button'),
            );
            const pendingToggleDisabled = toggleBtns.every(
              (b) => b.getAttribute('aria-disabled') === 'true' || b.disabled,
            );
            const clearBtn = Array.from(dialog.querySelectorAll('button[type="button"]')).find(
              (b) => (b.textContent || '').trim() === 'Clear date',
            );
            const pendingClearDisabled = Boolean(
              clearBtn && (clearBtn.getAttribute('aria-disabled') === 'true' || clearBtn.disabled),
            );
            const pendingStarDisabled = Array.from(
              dialog.querySelectorAll('.star-rating-btn, .star-rating-select'),
            ).every(
              (el) => el.getAttribute('aria-disabled') === 'true' || el.disabled,
            );

            // Attempt Escape, backdrop click, Close click, and Cancel click while pending
            dialog.dispatchEvent(new Event('cancel', { cancelable: true }));
            dialog.dispatchEvent(
              new MouseEvent('click', {
                bubbles: true,
                cancelable: true,
                detail: 1,
                clientX: 2,
                clientY: 2,
              }),
            );
            closeBtn.click();
            cancelBtn.click();
            await new Promise((r) => setTimeout(r, 20));
            const stillOpenAfterEscapeAndBackdropAndButtons = Boolean(
              document.querySelector('dialog[open][aria-labelledby="mark-read-title"]'),
            );

            // 4. Resolve with non-date 503 failure -> keeps modal open, omits aria-invalid on #mark-read-date
            await window.__lastEnhanceResultHandler({
              update: async () => {},
              result: {
                type: 'failure',
                status: 503,
                data: {
                  message: "Bookward's recommendation engine is unavailable.",
                  error: true,
                },
              },
            });
            await new Promise((r) => setTimeout(r, 25));
            const after503AriaInvalid = dateInput.getAttribute('aria-invalid');
            const after503AlertText = (
              dialog.querySelector('#mark-read-error')?.textContent || ''
            ).trim();

            // 5. Retry and resolve with 200 success -> force-closes modal cleanly
            window.__lastEnhanceResultHandler = null;
            form.requestSubmit(submitBtn);
            await new Promise((r) => setTimeout(r, 20));
            await window.__lastEnhanceResultHandler({
              update: async () => {},
              result: {
                type: 'success',
                status: 200,
                data: { message: 'Marked Read.' },
              },
            });
            for (let i = 0; i < 20 && document.querySelector('dialog[open][aria-labelledby="mark-read-title"]'); i++) {
              await new Promise((r) => setTimeout(r, 20));
            }
            const closedAfterSuccess = !document.querySelector(
              'dialog[open][aria-labelledby="mark-read-title"]',
            );

            return {
              cardCountBefore,
              cardCountAfterInvalidDate,
              pendingTriggeredOnInvalid,
              invalidAriaInvalid,
              invalidAriaDescribedby,
              invalidAlertId,
              invalidAlertText,
              afterEditAriaInvalid,
              afterEditAriaDescribedby,
              afterEditAlertPresent,
              pendingActiveElementId,
              pendingDateReadOnly,
              pendingSubmitAriaDisabled,
              pendingCloseDisabled,
              pendingCancelDisabled,
              pendingToggleDisabled,
              pendingClearDisabled,
              pendingStarDisabled,
              stillOpenAfterEscapeAndBackdropAndButtons,
              after503AriaInvalid,
              after503AlertText,
              closedAfterSuccess,
            };
          })()`);

          expect(interactionAudit.cardCountBefore).toBeGreaterThan(0);
          expect(interactionAudit).toEqual({
            cardCountBefore: interactionAudit.cardCountBefore,
            cardCountAfterInvalidDate: interactionAudit.cardCountBefore,
            pendingTriggeredOnInvalid: false,
            invalidAriaInvalid: "true",
            invalidAriaDescribedby: "mark-read-date-error mark-read-date-hint",
            invalidAlertId: "mark-read-date-error",
            invalidAlertText: "Completion date cannot be in the future.",
            afterEditAriaInvalid: null,
            afterEditAriaDescribedby: "mark-read-date-hint",
            afterEditAlertPresent: false,
            pendingActiveElementId: "mark-read-date",
            pendingDateReadOnly: true,
            pendingSubmitAriaDisabled: "true",
            pendingCloseDisabled: true,
            pendingCancelDisabled: true,
            pendingToggleDisabled: true,
            pendingClearDisabled: true,
            pendingStarDisabled: true,
            stillOpenAfterEscapeAndBackdropAndButtons: true,
            after503AriaInvalid: null,
            after503AlertText: "Bookward's recommendation engine is unavailable.",
            closedAfterSuccess: true,
          });
        });
      });
    },
    90_000,
  );
});
