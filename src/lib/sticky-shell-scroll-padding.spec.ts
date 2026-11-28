import { spawn, type ChildProcess } from "node:child_process";
import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import { homedir, tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { svelte } from "@sveltejs/vite-plugin-svelte";
import tailwindcss from "@tailwindcss/vite";
import { parse } from "svelte/compiler";
import { build, type Plugin } from "vite";
import { describe, expect, it } from "vitest";

const LIB_DIR = dirname(fileURLToPath(import.meta.url));
const PROJECT_ROOT = resolve(LIB_DIR, "../..");
const ROUTES_DIR = join(LIB_DIR, "../routes");

type ElementMatch = {
  name: string;
  start: number;
  end: number;
  attributes: Map<string, string>;
};

const standalonePages = [
  "../routes/account/+page.svelte",
  "../routes/admin/+page.svelte",
  "../routes/login/+page.svelte",
  "../routes/+error.svelte",
];

function readRelative(relativePath: string): string {
  return readFileSync(fileURLToPath(new URL(relativePath, import.meta.url)), "utf8");
}

function collectElements(node: unknown): ElementMatch[] {
  if (!node || typeof node !== "object") return [];
  const record = node as Record<string, unknown>;
  const found: ElementMatch[] = [];

  if (
    (record.type === "RegularElement" || record.type === "Component") &&
    typeof record.name === "string"
  ) {
    const rawAttributes = (record.attributes as Array<{
      type: string;
      name?: string;
      value?: true | Array<{ type?: string; data?: string }>;
    }>) ?? [];
    const attributes = new Map<string, string>();
    for (const attribute of rawAttributes) {
      if (attribute.type !== "Attribute" || !attribute.name) continue;
      if (attribute.value === true || !Array.isArray(attribute.value)) {
        attributes.set(attribute.name, "");
      } else {
        attributes.set(
          attribute.name,
          attribute.value.map((part) => part.data ?? "").join(""),
        );
      }
    }
    found.push({
      name: record.name,
      start: record.start as number,
      end: record.end as number,
      attributes,
    });
  }

  for (const value of Object.values(record)) {
    if (Array.isArray(value)) {
      for (const child of value) found.push(...collectElements(child));
    } else if (value && typeof value === "object") {
      found.push(...collectElements(value));
    }
  }
  return found;
}

function findChromeBinary(): string | null {
  const pwRoot = join(homedir(), ".cache/ms-playwright");
  const pwHeadlessShell = existsSync(pwRoot)
    ? readdirSync(pwRoot)
        .filter((name) => name.startsWith("chromium_headless_shell-"))
        .sort()
        .reverse()
        .map((name) =>
          join(pwRoot, name, "chrome-headless-shell-linux64/chrome-headless-shell"),
        )
    : [];
  const pwCandidates = existsSync(pwRoot)
    ? readdirSync(pwRoot)
        .filter((name) => name.startsWith("chromium-"))
        .sort()
        .reverse()
        .map((name) => join(pwRoot, name, "chrome-linux64/chrome"))
    : [];
  const candidates = [
    process.env.CHROME_BIN,
    ...pwHeadlessShell,
    ...pwCandidates,
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
  ];
  for (const candidate of candidates) {
    if (candidate && existsSync(candidate)) return candidate;
  }
  return null;
}

function getFreePort(): Promise<number> {
  return new Promise((resolvePort, reject) => {
    const server = net.createServer();
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      const port = typeof address === "object" && address ? address.port : 0;
      server.close((err) => (err ? reject(err) : resolvePort(port)));
    });
    server.on("error", reject);
  });
}

class CdpClient {
  private ws: WebSocket | null = null;
  private nextId = 1;
  private pending = new Map<
    number,
    { resolve: (value: unknown) => void; reject: (err: Error) => void }
  >();

  constructor(private readonly wsUrl: string) {}

  async connect(): Promise<void> {
    const ws = new WebSocket(this.wsUrl);
    this.ws = ws;
    await new Promise<void>((resolveOpen, rejectOpen) => {
      ws.addEventListener("open", () => resolveOpen(), { once: true });
      ws.addEventListener("error", () => rejectOpen(new Error("CDP WebSocket error")), {
        once: true,
      });
    });
    ws.addEventListener("message", (event) => {
      const payload = JSON.parse(String(event.data)) as {
        id?: number;
        result?: unknown;
        error?: unknown;
      };
      if (!payload.id) return;
      const waiter = this.pending.get(payload.id);
      if (!waiter) return;
      this.pending.delete(payload.id);
      if (payload.error) waiter.reject(new Error(JSON.stringify(payload.error)));
      else waiter.resolve(payload.result);
    });
  }

  send<T = Record<string, unknown>>(
    method: string,
    params: Record<string, unknown> = {},
  ): Promise<T> {
    const id = this.nextId++;
    return new Promise<T>((resolveSend, rejectSend) => {
      this.pending.set(id, {
        resolve: resolveSend as (value: unknown) => void,
        reject: rejectSend,
      });
      this.ws?.send(JSON.stringify({ id, method, params }));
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
    this.ws?.close();
  }
}

async function buildReaderShellHarness() {
  const virtualEntryId = "\0virtual:scrollport-harness-entry.js";
  const virtualPageStateId = "\0virtual:scrollport-app-state.svelte.js";
  const virtualFormsId = "\0virtual:scrollport-app-forms.js";
  const virtualNavId = "\0virtual:scrollport-app-navigation.js";

  const virtualKitPlugin: Plugin = {
    name: "virtual-scrollport-kit-shims",
    resolveId(id) {
      if (id === "virtual:scrollport-harness-entry.js") return virtualEntryId;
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
            status: 200,
            error: null,
            data: {},
            form: null,
            state: {},
          });
          export const harnessProps = $state({ data: null, form: null });
          export function setHarnessPage(patch) {
            if (patch.href) page.url = new URL(patch.href, window.location.origin);
          }
        `;
      }
      if (id === virtualFormsId) {
        return `
          export function enhance(formElement) {
            const onSubmit = (event) => event.preventDefault();
            formElement.addEventListener('submit', onSubmit);
            return { destroy() { formElement.removeEventListener('submit', onSubmit); } };
          }
          export async function applyAction() {}
          export function deserialize(result) { return JSON.parse(result); }
        `;
      }
      if (id === virtualNavId) {
        return `
          import { setHarnessPage } from '$app/state';
          export function pushState(url) {
            const resolved = new URL(url, window.location.href);
            window.history.replaceState({}, '', resolved);
            setHarnessPage({ href: resolved.href });
          }
          export async function invalidateAll() {}
        `;
      }
      if (id === virtualEntryId) {
        return `
          import { flushSync, mount, unmount } from 'svelte';
          import { harnessProps, setHarnessPage } from '$app/state';
          import '${join(ROUTES_DIR, "layout.css")}';
          import HomePage from '${join(ROUTES_DIR, "+page.svelte")}';

          let currentInstance = null;

          window.__shellHarness = {
            mountHome(data, form = null, href = '/') {
              const target = document.getElementById('app');
              if (currentInstance) {
                unmount(currentInstance);
                currentInstance = null;
              }
              target.innerHTML = '';
              window.history.replaceState({}, '', href);
              setHarnessPage({ href });
              harnessProps.data = data;
              harnessProps.form = form;
              flushSync(() => {
                currentInstance = mount(HomePage, {
                  target,
                  props: {
                    get data() { return harnessProps.data; },
                    get form() { return harnessProps.form; },
                  },
                });
              });
              return true;
            },
            setForm(nextForm) {
              flushSync(() => {
                harnessProps.form = nextForm;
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
      svelte({
        compilerOptions: {
          runes: ({ filename }) =>
            filename.split(/[/\\]/).includes("node_modules") ? undefined : true,
        },
      }),
    ],
    build: {
      write: false,
      target: "esnext",
      minify: false,
      cssCodeSplit: false,
      rollupOptions: {
        input: "virtual:scrollport-harness-entry.js",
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
        files.set(urlPath, { body: item.source, contentType });
        if (item.fileName.endsWith(".css")) {
          cssLinks.push(`<link rel="stylesheet" href="${urlPath}" />`);
        }
      }
    }
  }

  files.set("/", {
    body: `<!doctype html>
<html lang="en" data-theme="cerberus" data-mode="dark" data-color-scheme="dark" class="dark">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  ${cssLinks.join("\n  ")}
</head>
<body class="m-0 bg-surface-50-950 text-surface-900-100">
  <div id="app"></div>
  <script type="module" src="/assets/entry.js"></script>
</body>
</html>`,
    contentType: "text/html; charset=utf-8",
  });

  return files;
}

function createFixtureData() {
  const recommended = Array.from({ length: 6 }, (_, idx) => ({
    id: 101 + idx,
    title: `Wayfarers Chronicle Book ${idx + 1}`,
    author: "Becky Chambers",
    synopsis: "A crew journeys across deep space in search of connection and home.",
    cover_url: "",
    source_url: `https://books.example.org/wayfarers/${idx + 1}`,
    published_on: "2026-03-01",
    published_kind: "published",
    genres: ["Science Fiction", "Space Opera"],
    score: 94 - idx,
    metadata_confidence: 0.95,
    reason: "Matches your high ratings for character-driven speculative fiction.",
    status: "recommended",
    source_name: "Locus Recommended Reading",
    recommendation_run_id: "run-1",
  }));
  const saved = {
    ...recommended[0],
    id: 201,
    title: "A Memory Called Empire",
    author: "Arkady Martine",
    status: "saved",
  };

  return {
    user: {
      id: "u-1",
      username: "reader",
      display_name: "Reader",
      role: "admin",
      profile_id: "p-1",
    },
    recommendation_run_id: "run-1",
    books: [...recommended, saved],
    recommendations_has_more: false,
    recommendation_genres: ["Science Fiction", "Space Opera"],
    decisions: [],
    decisions_has_more: false,
    decision_genres: [],
    history: [],
    readCount: 10,
    backupStatus: {
      enabled: true,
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
      goodreads_url: "",
      goodreads_rss_last_sync_at: "",
      goodreads_rss_last_status: "",
      goodreads_rss_last_attempt_at: "",
      goodreads_rss_last_error: "",
      default_source_enabled: 1,
      librar_url: "",
      librar_connected: 0,
      embedding_backend: "local",
      embedding_model: "hashing-768",
      embedding_url: "",
      embedding_api_key_set: false,
      librarr_url: "",
      librarr_api_key_set: false,
      nyt_api_key_set: false,
      google_books_api_key_set: false,
      librarr_media_type: "ebook" as const,
      source_sync_interval_hours: 24,
      llm_rerank: {
        enabled: false,
        provider: "openai_compatible",
        api_url: "",
        model: "",
        api_key_set: false,
      },
      digest: {
        enabled: false,
        channels: [] as Array<"discord" | "email">,
        day: 1,
        time: "08:00",
        timezone: "UTC",
        minimum_score: 75,
        maximum_books: 5,
        only_new: true,
        app_url: "http://127.0.0.1:3000",
        discord_webhook_set: false,
        email_to: "",
        email_from: "",
        smtp_host: "",
        smtp_port: 587,
        smtp_security: "starttls" as const,
        smtp_username_set: false,
        smtp_password_set: false,
        last_delivery: null,
      },
      api_tokens: [],
    },
  };
}

describe("sticky shell scroll padding (WCAG 2.2 C43)", () => {
  it("scopes data-sticky-shell, bounds #main-content above mobile nav, and promotes Discover read menus to PopoverDialog topLayer", () => {
    const readerSource = readRelative("../routes/+page.svelte");
    const elements = collectElements(parse(readerSource, { modern: true }).fragment);

    const stickyShells = elements.filter((el) => el.attributes.has("data-sticky-shell"));
    expect(stickyShells).toHaveLength(1);
    const [shell] = stickyShells;

    const stickyHeader = elements.find(
      (el) => el.name === "header" && (el.attributes.get("class") ?? "").includes("sticky top-0"),
    );
    const mainContent = elements.find(
      (el) => el.name === "main" && el.attributes.get("id") === "main-content",
    );
    const mobileNav = elements.find(
      (el) =>
        el.name === "nav" &&
        el.attributes.get("aria-label") === "Mobile navigation" &&
        (el.attributes.get("class") ?? "").includes("md:hidden"),
    );

    expect(stickyHeader, "reader shell should contain sticky top header").toBeDefined();
    expect(mainContent, "reader shell should contain #main-content").toBeDefined();
    expect(mobileNav, "reader shell should contain md:hidden mobile nav").toBeDefined();

    for (const landmark of [stickyHeader!, mainContent!, mobileNav!]) {
      expect(landmark.start).toBeGreaterThanOrEqual(shell.start);
      expect(landmark.end).toBeLessThanOrEqual(shell.end);
    }
    expect(mainContent!.start).toBeGreaterThan(stickyHeader!.end);
    expect(mainContent!.end).toBeLessThan(mobileNav!.start);

    const mainClasses = (mainContent!.attributes.get("class") ?? "").split(/\s+/);
    expect(mainClasses).toContain("overflow-y-auto");
    expect(mainClasses).toContain("md:overflow-y-visible");

    const centeredWrapperInsideMain = elements.find(
      (el) =>
        el.name === "div" &&
        el.start > mainContent!.start &&
        el.end < mainContent!.end &&
        (el.attributes.get("class") ?? "").includes("max-w-7xl"),
    );
    expect(
      centeredWrapperInsideMain,
      "centered max-w-7xl wrapper should live inside #main-content",
    ).toBeDefined();

    expect(readerSource).not.toContain("data-read-menu-root");
    expect(readerSource).not.toContain("data-read-menu-trigger");
    const readMenuPopover = elements.find(
      (el) =>
        el.name === "PopoverDialog" &&
        el.attributes.has("topLayer") &&
        (el.attributes.get("triggerTitle") ?? "") === "More options",
    );
    expect(
      readMenuPopover,
      "Discover read menu should use PopoverDialog topLayer",
    ).toBeDefined();

    const librarrForm = elements.find((el) => el.attributes.get("id") === "librarr-settings");
    expect(librarrForm, "#librarr-settings form should exist").toBeDefined();
    const librarrClasses = (librarrForm!.attributes.get("class") ?? "").split(/\s+/);
    expect(librarrClasses).toContain("scroll-mt-4");
    expect(librarrClasses).not.toContain("scroll-mt-24");

    const srOnlySwitches = elements.filter((el) => el.name === "SwitchControl");
    expect(srOnlySwitches.length).toBeGreaterThanOrEqual(4);
    for (const control of srOnlySwitches) {
      expect(control.start).toBeGreaterThanOrEqual(shell.start);
      expect(control.end).toBeLessThanOrEqual(shell.end);
    }

    for (const page of standalonePages) {
      const standaloneElements = collectElements(
        parse(readRelative(page), { modern: true }).fragment,
      );
      const leaked = standaloneElements.filter((el) => el.attributes.has("data-sticky-shell"));
      expect(leaked, `${page} should not set data-sticky-shell`).toEqual([]);
    }
  });

  it("defines scoped root scroll-padding, bounded mobile 100dvh scrollport, and 20rem reflow rules in layout.css", () => {
    const css = readRelative("../routes/layout.css");

    expect(css).toMatch(
      /html:has\(\[data-sticky-shell\]\)\s*\{[^}]*scroll-padding-top:\s*calc\(5rem\s*\+\s*env\(safe-area-inset-top,\s*0px\)\);[^}]*scroll-padding-bottom:\s*calc\(5rem\s*\+\s*env\(safe-area-inset-bottom,\s*0px\)\);[^}]*\}/s,
    );
    expect(css).toMatch(
      /@media\s*\(min-width:\s*48rem\)\s*\{\s*html:has\(\[data-sticky-shell\]\)\s*\{\s*scroll-padding-bottom:\s*0;\s*\}\s*\}/s,
    );
    expect(css).toMatch(
      /@media\s*\(width\s*<\s*48rem\)\s*and\s*\(height\s*>\s*20rem\)\s*\{[\s\S]*?\[data-sticky-shell\]:not\(\[data-shell-reflow\]\)\s*\{[^}]*height:\s*100dvh;[\s\S]*?\[data-sticky-shell\]:not\(\[data-shell-reflow\]\)\s*>\s*#main-content\s*\{[^}]*overflow-y:\s*auto;/,
    );
    expect(css).toMatch(
      /@media\s*\(max-height:\s*20rem\)\s*\{[\s\S]*?\[data-sticky-shell\]\s*>\s*#main-content\s*\{[^}]*overflow-y:\s*visible;/,
    );
    expect(css).toMatch(
      /\[data-sticky-shell\]\s+\[role=["']switch["']\]\s*\{\s*scroll-margin-block:\s*4rem;\s*\}/s,
    );
    expect(css).not.toMatch(/(?:^|\n)\s*html\s*\{[^}]*scroll-padding/s);
  });

  const chromeIt = findChromeBinary() ? it : it.skip;

  chromeIt(
    "verifies in Chromium 390x844 mobile scrollport bounds, <nav> targets, undoBanner clearance on Shift+Tab and goToLibrarrSettings, and top-layer Mark Read popover focus restoration",
    async () => {
      const files = await buildReaderShellHarness();
      const data = createFixtureData();
      const server = http.createServer((req, res) => {
        const reqUrl = new URL(req.url ?? "/", "http://127.0.0.1");
        if (reqUrl.pathname.startsWith("/api/telemetry")) {
          res.writeHead(204);
          res.end();
          return;
        }
        const asset = files.get(reqUrl.pathname);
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
      const baseUrl = `http://127.0.0.1:${port}`;
      const binary = findChromeBinary()!;
      const tempDir = mkdtempSync(join(tmpdir(), "bookward-sticky-shell-spec-"));
      const debugPort = await getFreePort();
      let proc: ChildProcess | null = null;
      let cdp: CdpClient | null = null;

      try {
        proc = spawn(
          binary,
          [
            ...(binary.includes("chrome-headless-shell") ? [] : ["--headless=new"]),
            "--no-sandbox",
            "--disable-gpu",
            "--disable-dev-shm-usage",
            "--force-prefers-reduced-motion",
            `--remote-debugging-port=${debugPort}`,
            `--user-data-dir=${tempDir}`,
            "about:blank",
          ],
          { stdio: "ignore" },
        );

        let wsUrl = "";
        for (let attempt = 0; attempt < 80; attempt++) {
          try {
            const res = await fetch(`http://127.0.0.1:${debugPort}/json/list`);
            if (res.ok) {
              const targets = (await res.json()) as Array<{
                type: string;
                webSocketDebuggerUrl?: string;
              }>;
              const page = targets.find((t) => t.type === "page");
              if (page?.webSocketDebuggerUrl) {
                wsUrl = page.webSocketDebuggerUrl;
                break;
              }
            }
          } catch {}
          await new Promise((r) => setTimeout(r, 50));
        }
        expect(wsUrl).not.toBe("");

        cdp = new CdpClient(wsUrl);
        await cdp.connect();
        await cdp.send("Page.enable");
        await cdp.send("Runtime.enable");
        await cdp.send("Emulation.setDeviceMetricsOverride", {
          width: 390,
          height: 844,
          deviceScaleFactor: 2,
          mobile: true,
        });
        await cdp.send("Page.navigate", { url: baseUrl });

        for (let attempt = 0; attempt < 80; attempt++) {
          const ready = await cdp.eval<boolean>(
            "typeof window.__shellHarness?.mountHome === 'function'",
          );
          if (ready) break;
          await new Promise((r) => setTimeout(r, 50));
        }

        const undoForm = {
          message: 'Shortlisted "Wayfarers Chronicle Book 1".',
          id: 101,
          undo_id: 901,
          undo_label: "shortlisting Wayfarers Chronicle Book 1",
        };
        await cdp.eval(
          `window.__shellHarness.mountHome(${JSON.stringify(data)}, ${JSON.stringify(undoForm)}, '/')`,
        );
        await new Promise((r) => setTimeout(r, 60));

        // 1. Verify bounded 390x844 #main-content scrollport above <nav> and >=24x24 <nav> touch targets
        const scrollportMetrics = await cdp.eval<{
          shellHeight: number;
          mainOverflowY: string;
          headerBottom: number;
          mainTop: number;
          mainBottom: number;
          navTop: number;
          navTargetsValid: boolean;
          obscuredByNavCount: number;
          bottomControlsReachable: boolean;
        }>(`(() => {
          const shell = document.querySelector('[data-sticky-shell]');
          const header = shell.querySelector('header');
          const main = document.getElementById('main-content');
          const nav = document.querySelector('nav[aria-label="Mobile navigation"]');
          const hr = header.getBoundingClientRect();
          const mr = main.getBoundingClientRect();
          const nr = nav.getBoundingClientRect();

          const navBtns = Array.from(nav.querySelectorAll('button'));
          const navTargetsValid = navBtns.length === 5 && navBtns.every((btn) => {
            const r = btn.getBoundingClientRect();
            const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
            return r.width >= 24 && r.height >= 24 && Boolean(hit && (hit === btn || btn.contains(hit)));
          });

          // Check at mid-scroll that no visible control inside #main-content is painted over by <nav>
          main.scrollTop = 180;
          let obscuredByNavCount = 0;
          for (const ctrl of main.querySelectorAll('button, a[href], input:not([type="hidden"]), summary')) {
            if (ctrl.closest('[hidden]') || ctrl.classList.contains('sr-only')) continue;
            const r = ctrl.getBoundingClientRect();
            if (r.height === 0 || r.bottom <= mr.top || r.top >= mr.bottom) continue;
            // Visible slice within #main-content scrollport never overlaps <nav>
            const visibleBottom = Math.min(r.bottom, mr.bottom);
            if (visibleBottom > nr.top + 0.5) obscuredByNavCount++;
          }

          // Scroll #main-content to the bottom and verify the last card's bottom action buttons sit completely above <nav>
          main.scrollTop = main.scrollHeight;
          const articles = main.querySelectorAll('article');
          const lastArticle = articles[articles.length - 1];
          const lastBtns = Array.from(
            lastArticle.querySelectorAll(
              'button[aria-label^="Shortlist:"], button[aria-label^="Pass on "], button[aria-label^="Maybe later on "], button[aria-controls^="read-menu-panel-"]',
            ),
          );
          const bottomControlsReachable = lastBtns.length === 4 && lastBtns.every((b) => {
            const r = b.getBoundingClientRect();
            const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
            return r.bottom <= nr.top + 0.5 && r.height >= 24 && r.width >= 24 && Boolean(hit && (hit === b || b.contains(hit)));
          });

          return {
            shellHeight: Math.round(shell.getBoundingClientRect().height),
            mainOverflowY: getComputedStyle(main).overflowY,
            headerBottom: Math.round(hr.bottom * 10) / 10,
            mainTop: Math.round(mr.top * 10) / 10,
            mainBottom: Math.round(mr.bottom * 10) / 10,
            navTop: Math.round(nr.top * 10) / 10,
            navTargetsValid,
            obscuredByNavCount,
            bottomControlsReachable,
          };
        })()`);

        expect(scrollportMetrics.shellHeight).toBe(844);
        expect(scrollportMetrics.mainOverflowY).toBe("auto");
        expect(scrollportMetrics.mainTop).toBeGreaterThanOrEqual(scrollportMetrics.headerBottom - 0.5);
        expect(scrollportMetrics.mainBottom).toBeLessThanOrEqual(scrollportMetrics.navTop + 0.5);
        expect(scrollportMetrics.navTargetsValid).toBe(true);
        expect(scrollportMetrics.obscuredByNavCount).toBe(0);
        expect(scrollportMetrics.bottomControlsReachable).toBe(true);

        // 2. Verify Shift+Tab keyboard focus clears active undoBanner (WCAG 2.2 SC 2.4.11)
        await cdp.eval(`(() => {
          const main = document.getElementById('main-content');
          main.scrollTop = 520;
          const summaries = main.querySelectorAll('article summary');
          summaries[2].focus({ preventScroll: true });
        })()`);

        const shiftTabClearance = [];
        for (let step = 0; step < 6; step++) {
          await cdp.send("Input.dispatchKeyEvent", {
            type: "keyDown",
            key: "Tab",
            code: "Tab",
            windowsVirtualKeyCode: 9,
            modifiers: 8, // Shift
          });
          await cdp.send("Input.dispatchKeyEvent", {
            type: "keyUp",
            key: "Tab",
            code: "Tab",
            windowsVirtualKeyCode: 9,
            modifiers: 8,
          });
          const stepCheck = await cdp.eval<{
            inMain: boolean;
            activeTop: number;
            bannerBottom: number;
          }>(`(() => {
            const main = document.getElementById('main-content');
            const active = document.activeElement;
            const banner = document.querySelector('[aria-label="Decision undo notification"]');
            const ar = active ? active.getBoundingClientRect() : { top: 0 };
            const br = banner ? banner.getBoundingClientRect() : { bottom: 0 };
            return {
              inMain: Boolean(active && main.contains(active)),
              activeTop: Math.round(ar.top * 10) / 10,
              bannerBottom: Math.round(br.bottom * 10) / 10,
            };
          })()`);
          if (stepCheck.inMain) {
            shiftTabClearance.push(stepCheck);
          }
        }
        expect(shiftTabClearance.length).toBeGreaterThanOrEqual(4);
        for (const item of shiftTabClearance) {
          expect(item.activeTop).toBeGreaterThanOrEqual(item.bannerBottom - 0.5);
        }

        // 3. Verify switching views via mobile <nav> resets #main-content.scrollTop, and goToLibrarrSettings clears undoBanner
        const librarrClearance = await cdp.eval<{
          savedScrollReset: boolean;
          headingTop: number;
          bannerBottom: number;
          mainScrollPaddingTop: number;
        }>(`(async () => {
          const main = document.getElementById('main-content');
          main.scrollTop = 300;
          const savedNavBtn = Array.from(
            document.querySelectorAll('nav[aria-label="Mobile navigation"] button'),
          ).find((b) => b.textContent.includes('Saved'));
          savedNavBtn.click();
          await new Promise((r) => setTimeout(r, 30));
          const savedScrollReset = main.scrollTop === 0;

          const setupLibrarrBtn = Array.from(main.querySelectorAll('button')).find((b) =>
            (b.textContent || '').includes('Set up Librarr'),
          );
          setupLibrarrBtn.click();
          await new Promise((r) => setTimeout(r, 60));

          const heading = document.querySelector('#librarr-settings h2');
          const banner = document.querySelector('[aria-label="Decision undo notification"]');
          return {
            savedScrollReset,
            headingTop: Math.round(heading.getBoundingClientRect().top * 10) / 10,
            bannerBottom: Math.round(banner.getBoundingClientRect().bottom * 10) / 10,
            mainScrollPaddingTop: parseFloat(getComputedStyle(main).scrollPaddingTop),
          };
        })()`);
        expect(librarrClearance.savedScrollReset).toBe(true);
        expect(librarrClearance.headingTop).toBeGreaterThanOrEqual(librarrClearance.bannerBottom);

        // 4. Verify clamping to half scrollport height when transientNotice stacks below undoBanner on a shorter scrollport
        await cdp.send("Emulation.setDeviceMetricsOverride", {
          width: 390,
          height: 400,
          deviceScaleFactor: 2,
          mobile: true,
        });
        await cdp.eval(`window.__shellHarness.setForm({
          message: 'Temporary error while syncing feed.',
          error: true,
        })`);
        await new Promise((r) => setTimeout(r, 50));
        const clampMetrics = await cdp.eval<{
          hasBothBanners: boolean;
          mainPadding: number;
          halfMainHeight: number;
          docPadding: number;
          halfDocHeight: number;
        }>(`(() => {
          const main = document.getElementById('main-content');
          const hasUndo = Boolean(document.querySelector('[aria-label="Decision undo notification"]'));
          const hasTransient = Boolean(document.querySelector('[aria-label="Action error notification"]'));
          return {
            hasBothBanners: hasUndo && hasTransient,
            mainPadding: parseFloat(getComputedStyle(main).scrollPaddingTop),
            halfMainHeight: Math.floor(main.clientHeight * 0.5),
            docPadding: parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop),
            halfDocHeight: Math.floor(window.innerHeight * 0.5),
          };
        })()`);
        expect(clampMetrics.hasBothBanners).toBe(true);
        expect(clampMetrics.mainPadding).toBeLessThanOrEqual(clampMetrics.halfMainHeight);
        expect(clampMetrics.docPadding).toBeLessThanOrEqual(clampMetrics.halfDocHeight);

        // 5. Verify Discover read menu PopoverDialog topLayer flips below <header>, keeps <article> overflow-hidden, opens Mark Read, and restores trigger focus
        await cdp.send("Emulation.setDeviceMetricsOverride", {
          width: 390,
          height: 844,
          deviceScaleFactor: 2,
          mobile: true,
        });
        await cdp.eval(`window.__shellHarness.mountHome(${JSON.stringify(data)}, null, '/')`);
        await new Promise((r) => setTimeout(r, 50));

        const readMenuMetrics = await cdp.eval<{
          articleOverflowX: string;
          articleOverflowY: string;
          isPopoverOpen: boolean;
          panelTop: number;
          headerBottom: number;
          markReadHit: boolean;
          modalOpenedHistorical: boolean;
          focusRestoredToTrigger: boolean;
        }>(`(async () => {
          const main = document.getElementById('main-content');
          const header = document.querySelector('[data-sticky-shell] > header');
          const firstArticle = main.querySelector('article');
          const trigger = firstArticle.querySelector('button[aria-controls^="read-menu-panel-"]');
          const panelId = trigger.getAttribute('aria-controls');

          // Scroll #main-content so the trigger sits right under <header> (tight top space)
          const hr = header.getBoundingClientRect();
          const trInitial = trigger.getBoundingClientRect();
          main.scrollTop += Math.max(0, trInitial.top - (hr.bottom + 12));
          await new Promise((r) => setTimeout(r, 30));

          trigger.click();
          await new Promise((r) => setTimeout(r, 40));

          const panel = document.getElementById(panelId);
          const pr = panel.getBoundingClientRect();
          const markReadBtn = panel.querySelector('button[aria-label^="Mark Read:"]');
          const mr = markReadBtn.getBoundingClientRect();
          const hit = document.elementFromPoint(mr.left + mr.width / 2, mr.top + mr.height / 2);
          const markReadHit = Boolean(hit && (hit === markReadBtn || markReadBtn.contains(hit)));
          const isPopoverOpen = panel.matches(':popover-open');
          const articleStyle = getComputedStyle(firstArticle);

          markReadBtn.click();
          await new Promise((r) => setTimeout(r, 40));

          const dialog = document.querySelector('dialog[open][aria-labelledby="mark-read-title"]');
          const pastBtn = dialog
            ? Array.from(dialog.querySelectorAll('button')).find((b) =>
                (b.textContent || '').includes('Read in the past'),
              )
            : null;
          const modalOpenedHistorical = Boolean(
            dialog && dialog.matches(':modal') && pastBtn?.getAttribute('aria-pressed') === 'true',
          );

          dialog.querySelector('button[aria-label="Close Mark Read dialog"]').click();
          await new Promise((r) => setTimeout(r, 40));

          return {
            articleOverflowX: articleStyle.overflowX,
            articleOverflowY: articleStyle.overflowY,
            isPopoverOpen,
            panelTop: Math.round(pr.top * 10) / 10,
            headerBottom: Math.round(hr.bottom * 10) / 10,
            markReadHit,
            modalOpenedHistorical,
            focusRestoredToTrigger: document.activeElement === trigger,
          };
        })()`);

        expect(readMenuMetrics.articleOverflowX).toBe("hidden");
        expect(readMenuMetrics.articleOverflowY).toBe("hidden");
        expect(readMenuMetrics.isPopoverOpen).toBe(true);
        expect(readMenuMetrics.panelTop).toBeGreaterThanOrEqual(readMenuMetrics.headerBottom + 7.5);
        expect(readMenuMetrics.markReadHit).toBe(true);
        expect(readMenuMetrics.modalOpenedHistorical).toBe(true);
        expect(readMenuMetrics.focusRestoredToTrigger).toBe(true);

        // 6. Verify 320x256 short-viewport reflow and 1280x800 desktop window scrolling stay single-scroller
        await cdp.send("Emulation.setDeviceMetricsOverride", {
          width: 320,
          height: 256,
          deviceScaleFactor: 2,
          mobile: true,
        });
        await new Promise((r) => setTimeout(r, 30));
        expect(
          await cdp.eval<string>("getComputedStyle(document.getElementById('main-content')).overflowY"),
        ).toBe("visible");

        await cdp.send("Emulation.setDeviceMetricsOverride", {
          width: 1280,
          height: 800,
          deviceScaleFactor: 2,
          mobile: false,
        });
        await new Promise((r) => setTimeout(r, 30));
        expect(
          await cdp.eval<string>("getComputedStyle(document.getElementById('main-content')).overflowY"),
        ).toBe("visible");
      } finally {
        cdp?.close();
        proc?.kill("SIGTERM");
        await new Promise((r) => setTimeout(r, 100));
        rmSync(tempDir, { recursive: true, force: true });
        await new Promise<void>((resolveClose) => server.close(() => resolveClose()));
      }
    },
    45_000,
  );
});
