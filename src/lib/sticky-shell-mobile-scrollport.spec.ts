import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { svelte } from "@sveltejs/vite-plugin-svelte";
import tailwindcss from "@tailwindcss/vite";
import { parse } from "svelte/compiler";
import { build, type Plugin } from "vite";
import { describe, expect, it } from "vitest";
import { CdpBrowserSession } from "./components/svelte-dom-test-harness";
import { findChromeBinary, resolveChromeBinary } from "./test-chrome";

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

async function buildReaderShellBundle(): Promise<{ js: string; css: string }> {
  const virtualEntryId = "\0virtual:scrollport-harness-entry.svelte.ts";
  const virtualPageStateId = "\0virtual:scrollport-app-state.svelte.js";
  const virtualFormsId = "\0virtual:scrollport-app-forms.js";
  const virtualNavId = "\0virtual:scrollport-app-navigation.js";

  const virtualKitPlugin: Plugin = {
    name: "virtual-scrollport-kit-shims",
    enforce: "pre",
    resolveId(id) {
      if (id === "virtual:scrollport-harness-entry.svelte.ts") return virtualEntryId;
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
          export const harnessProps = $state({ data: null, form: null });
          export function setHarnessPage(patch) {
            if (patch.href) page.url = new URL(patch.href, 'http://bookward.test');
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
          import { harnessProps, setHarnessPage } from '$app/state';
          import '${join(ROUTES_DIR, "layout.css")}';
          import HomePage from '${join(ROUTES_DIR, "+page.svelte")}';

          if (!document.querySelector('meta[name="viewport"]')) {
            const viewportMeta = document.createElement('meta');
            viewportMeta.name = 'viewport';
            viewportMeta.content = 'width=device-width, initial-scale=1';
            document.head.appendChild(viewportMeta);
          }
          document.documentElement.dataset.theme = 'cerberus';
          document.documentElement.dataset.mode = 'dark';
          document.documentElement.dataset.colorScheme = 'dark';
          document.documentElement.classList.add('dark');
          document.body.className = 'm-0 bg-surface-50-950 text-surface-900-100';

          const nativeFetch = window.fetch.bind(window);
          window.fetch = async (input, init) => {
            const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
            const parsed = new URL(rawUrl, window.location.href);
            if (parsed.pathname.startsWith('/api/telemetry')) {
              return new Response(null, { status: 204 });
            }
            if (parsed.pathname === '/api/backups') {
              await new Promise((r) => setTimeout(r, 30));
              return new Response(
                JSON.stringify({
                  enabled: true,
                  interval_hours: 24,
                  retention_count: 7,
                  last_success_at: '2026-11-28T02:00:00Z',
                  last_error: null,
                  next_backup_at: '2026-11-29T02:00:00Z',
                  database_size_bytes: 524288,
                  live_size_bytes: 524288,
                  reclaimable_bytes: 0,
                  auto_vacuum_mode: 'incremental',
                  backup_total_size_bytes: 524288,
                  evidence_used_bytes: 65536,
                  evidence_quota_bytes: 536870912,
                  evidence_status: 'ok',
                  evidence_rotation_enabled: true,
                  retention_enabled: true,
                  backups: [
                    {
                      id: 'bookward-20261128T020000Z-a1b2c3d4',
                      created_at: '2026-11-28T02:00:00Z',
                      size_bytes: 524288,
                    },
                  ],
                }),
                { status: 200, headers: { 'content-type': 'application/json; charset=utf-8' } },
              );
            }
            if (parsed.pathname === '/api/candidates/quality') {
              return new Response(
                JSON.stringify({
                  statuses: [],
                  audit: { status: 'idle', active: false, remaining: 0, progress: 1, batch_size: 25 },
                }),
                { status: 200, headers: { 'content-type': 'application/json; charset=utf-8' } },
              );
            }
            return nativeFetch(input, init);
          };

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
      rolldownOptions: {
        input: "virtual:scrollport-harness-entry.svelte.ts",
        output: {
          format: "iife",
          name: "__ScrollportShellBundle",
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
    restoreFenced: false,
    restoreFenceDetail: "",
    recommendation_run_id: "run-1",
    books: [...recommended, saved],
    recommendations_has_more: false,
    recommendation_genres: ["Science Fiction", "Space Opera"],
    decisions: [],
    decisions_has_more: false,
    decision_genres: [],
    history: [],
    readCount: 10,
    candidateCount: 7,
    acceptedCandidateCount: 7,
    priorDecisionCount: 1,
    preparation: {
      active: false,
      scanning: false,
      scoring: false,
    },
    backupStatus: null,
    catalogQuality: null,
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

    const mountedReaderViews = elements.filter(
      (el) => el.name === "SourcesView" || el.name === "SettingsView",
    );
    expect(mountedReaderViews).toHaveLength(2);
    for (const viewEl of mountedReaderViews) {
      expect(viewEl.start).toBeGreaterThanOrEqual(mainContent!.start);
      expect(viewEl.end).toBeLessThanOrEqual(mainContent!.end);
    }

    const readerViewSources = [
      "./components/reader/SourcesView.svelte",
      "./components/reader/SettingsView.svelte",
      "./components/reader/ReadingHistoryPanel.svelte",
      "./components/reader/MarkReadModal.svelte",
      "./components/reader/LibrarrModal.svelte",
    ];
    const subviewElements = readerViewSources.flatMap((path) => {
      const els = collectElements(parse(readRelative(path), { modern: true }).fragment);
      expect(
        els.filter((el) => el.attributes.has("data-sticky-shell")),
        `${path} should not duplicate data-sticky-shell`,
      ).toEqual([]);
      return els;
    });
    const allReaderElements = [...elements, ...subviewElements];

    const librarrForm = allReaderElements.find((el) => el.attributes.get("id") === "librarr-settings");
    expect(librarrForm, "#librarr-settings form should exist").toBeDefined();
    const librarrClasses = (librarrForm!.attributes.get("class") ?? "").split(/\s+/);
    expect(librarrClasses).toContain("scroll-mt-4");
    expect(librarrClasses).not.toContain("scroll-mt-24");

    const csvImportForm = allReaderElements.find(
      (el) => el.attributes.get("id") === "csv-import-settings",
    );
    expect(csvImportForm, "#csv-import-settings form should exist").toBeDefined();
    expect(csvImportForm!.attributes.get("tabindex")).toBe("-1");
    const csvImportClasses = (csvImportForm!.attributes.get("class") ?? "").split(/\s+/);
    expect(csvImportClasses).toContain("scroll-mt-4");
    expect(csvImportClasses).not.toContain("scroll-mt-24");

    const srOnlySwitches = allReaderElements.filter((el) => el.name === "SwitchControl");
    expect(srOnlySwitches.length).toBeGreaterThanOrEqual(4);
    for (const control of elements.filter((el) => el.name === "SwitchControl")) {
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

  it("defines bounded mobile 100dvh scrollport and controller-driven 20rem reflow rules in layout.css", () => {
    const css = readRelative("../routes/layout.css");

    expect(css).toMatch(
      /@media\s*\(width\s*<\s*48rem\)\s*and\s*\(height\s*>\s*20rem\)\s*\{[\s\S]*?\[data-sticky-shell\]:not\(\[data-sticky-demoted=['"]true['"]\]\)\s*\{[^}]*height:\s*100dvh;[\s\S]*?\[data-sticky-shell\]:not\(\[data-sticky-demoted=['"]true['"]\]\)\s*>\s*#main-content\s*\{[^}]*overflow-y:\s*auto;/,
    );
    expect(css).toMatch(
      /@media\s*\(max-height:\s*20rem\)\s*\{[\s\S]*?\[data-sticky-shell\]\s+#main-content\s*\{[^}]*overflow-y:\s*visible;/,
    );
    expect(css).toMatch(
      /\[data-sticky-shell\]\s+\[role=["']switch["']\]\s*\{\s*scroll-margin-block:\s*var\(--sticky-shell-switch-scroll-margin,\s*4rem\);\s*\}/s,
    );
    expect(css).not.toContain("data-shell-reflow");
    expect(css).not.toMatch(/(?:^|\n)\s*html\s*\{[^}]*scroll-padding/s);
  });

  it("keeps scripts/reflow_overlay_audit.py aligned with prefix undo selectors, Discover Shift+Tab focus order, and view-change banner clearance", () => {
    const auditScript = readRelative("../../scripts/reflow_overlay_audit.py");

    expect(auditScript).not.toContain('[aria-label="Decision undo notification"]');
    expect(auditScript).toContain('[aria-label^="Decision undo notification"]');

    const sectionStart = auditScript.indexOf(
      "# 3. Active undoBanner clearance on Shift+Tab and goToLibrarrSettings (#librarr-settings)",
    );
    const sectionEnd = auditScript.indexOf('results["mobile_390x844"]');
    expect(sectionStart).toBeGreaterThanOrEqual(0);
    expect(sectionEnd).toBeGreaterThan(sectionStart);

    const mobileUndoSection = auditScript.slice(sectionStart, sectionEnd);
    const shortlistIdx = mobileUndoSection.indexOf('article button[aria-label^="Shortlist:"]');
    const waitUndoIdx = mobileUndoSection.indexOf(
      'wait_for_selector(\'[aria-label^="Decision undo notification"]\')',
    );
    const summaryIdx = mobileUndoSection.indexOf("article summary");
    const shiftTabIdx = mobileUndoSection.indexOf('press("Shift+Tab")');
    const settingsNavIdx = mobileUndoSection.indexOf(
      'nav[aria-label="Mobile navigation"] button:has-text("Settings")',
    );
    const savedNavIdx = mobileUndoSection.indexOf(
      'nav[aria-label="Mobile navigation"] button:has-text("Saved")',
    );
    const setupLibrarrIdx = mobileUndoSection.indexOf('button:has-text("Set up Librarr")');

    for (const idx of [
      shortlistIdx,
      waitUndoIdx,
      summaryIdx,
      shiftTabIdx,
      settingsNavIdx,
      savedNavIdx,
      setupLibrarrIdx,
    ]) {
      expect(idx).toBeGreaterThanOrEqual(0);
    }

    expect(shortlistIdx).toBeLessThan(waitUndoIdx);
    expect(waitUndoIdx).toBeLessThan(summaryIdx);
    expect(summaryIdx).toBeLessThan(shiftTabIdx);
    expect(shiftTabIdx).toBeLessThan(settingsNavIdx);
    expect(settingsNavIdx).toBeLessThan(savedNavIdx);
    expect(savedNavIdx).toBeLessThan(setupLibrarrIdx);

    expect(mobileUndoSection).toContain("#librarr-settings h2");
    expect(mobileUndoSection).toContain("if (!heading || banner) return false;");
    expect(mobileUndoSection).toContain("undoBannerCleared: !banner");
    expect(auditScript).toContain('assert mlc["undoBannerCleared"]');
  });

  const shouldSkipLocalBrowserSuite =
    !process.env.CHROME_BIN?.trim() &&
    process.env.CI !== "true" &&
    findChromeBinary() === null;
  const chromeIt = shouldSkipLocalBrowserSuite ? it.skip : it;

  chromeIt(
    "verifies in Chromium 390x844 mobile scrollport bounds, <nav> targets, undoBanner clearance on Shift+Tab and goToLibrarrSettings, and top-layer Mark Read popover focus restoration",
    async () => {
      resolveChromeBinary();
      const bundle = await buildReaderShellBundle();
      const data = createFixtureData();
      let cdp: CdpBrowserSession | null = null;

      try {
        cdp = await CdpBrowserSession.launch({ width: 390, height: 844 });
        await cdp.loadBundle(bundle);
        await cdp.send("Emulation.setDeviceMetricsOverride", {
          width: 390,
          height: 844,
          deviceScaleFactor: 2,
          mobile: true,
        });

        const harnessReady = await cdp.evaluate<boolean>(
          "typeof window.__shellHarness?.mountHome === 'function'",
        );
        expect(harnessReady).toBe(true);

        const undoForm = {
          message: 'Shortlisted "Wayfarers Chronicle Book 1".',
          id: 101,
          undo_id: 901,
          undo_label: "shortlisting Wayfarers Chronicle Book 1",
        };
        await cdp.evaluate(
          `window.__shellHarness.mountHome(${JSON.stringify(data)}, ${JSON.stringify(undoForm)}, '/')`,
        );
        await new Promise((r) => setTimeout(r, 60));

        // 1. Verify bounded 390x844 #main-content scrollport above <nav> and >=24x24 <nav> touch targets
        const scrollportMetrics = await cdp.evaluate<{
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
        await cdp.evaluate(`(() => {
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
          const stepCheck = await cdp.evaluate<{
            inMain: boolean;
            activeTop: number;
            bannerBottom: number;
          }>(`(() => {
            const main = document.getElementById('main-content');
            const active = document.activeElement;
            const banner = document.querySelector('[aria-label^="Decision undo notification"]');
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
        const librarrClearance = await cdp.evaluate<{
          savedScrollReset: boolean;
          backupExpanded: boolean;
          undoBannerCleared: boolean;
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
          let heading = null;
          let backupSelect = null;
          for (let i = 0; i < 100; i++) {
            await new Promise((r) => setTimeout(r, 20));
            heading = document.querySelector('#librarr-settings h2');
            backupSelect = document.querySelector('select[name="backupId"]');
            if (heading && backupSelect) break;
          }
          await new Promise((r) => setTimeout(r, 40));

          const banner = document.querySelector('[aria-label^="Decision undo notification"]');
          return {
            savedScrollReset,
            backupExpanded: Boolean(backupSelect),
            undoBannerCleared: !banner,
            headingTop: heading ? Math.round(heading.getBoundingClientRect().top * 10) / 10 : -1,
            bannerBottom: banner ? Math.round(banner.getBoundingClientRect().bottom * 10) / 10 : 0,
            mainScrollPaddingTop: parseFloat(getComputedStyle(main).scrollPaddingTop),
          };
        })()`);
        expect(librarrClearance.savedScrollReset).toBe(true);
        expect(librarrClearance.backupExpanded).toBe(true);
        expect(librarrClearance.undoBannerCleared).toBe(true);
        expect(librarrClearance.headingTop).toBeGreaterThanOrEqual(librarrClearance.bannerBottom);
        expect(librarrClearance.headingTop).toBeLessThanOrEqual(librarrClearance.bannerBottom + 160);

        // 4. Verify clamping to half scrollport height when transientNotice stacks below undoBanner on a shorter scrollport
        await cdp.send("Emulation.setDeviceMetricsOverride", {
          width: 390,
          height: 400,
          deviceScaleFactor: 2,
          mobile: true,
        });
        await cdp.evaluate(
          `window.__shellHarness.mountHome(${JSON.stringify(data)}, ${JSON.stringify(undoForm)}, '/')`,
        );
        await new Promise((r) => setTimeout(r, 50));
        await cdp.evaluate(`window.__shellHarness.setForm({
          message: 'Temporary error while syncing feed.',
          error: true,
        })`);
        await new Promise((r) => setTimeout(r, 50));
        const clampMetrics = await cdp.evaluate<{
          hasBothBanners: boolean;
          mainPadding: number;
          halfMainHeight: number;
          docPadding: number;
          halfDocHeight: number;
        }>(`(() => {
          const main = document.getElementById('main-content');
          const hasUndo = Boolean(document.querySelector('[aria-label^="Decision undo notification"]'));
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
        await cdp.evaluate(`window.__shellHarness.mountHome(${JSON.stringify(data)}, null, '/')`);
        await new Promise((r) => setTimeout(r, 50));

        const readMenuMetrics = await cdp.evaluate<{
          articleOverflowX: string;
          articleOverflowY: string;
          isPopoverOpen: boolean;
          panelTop: number;
          panelBottom: number;
          headerBottom: number;
          navTop: number;
          markReadHit: boolean;
          modalOpenedHistorical: boolean;
          focusRestoredToTrigger: boolean;
        }>(`(async () => {
          const main = document.getElementById('main-content');
          const header = document.querySelector('[data-sticky-shell] > header');
          const nav = document.querySelector('nav[aria-label="Mobile navigation"]');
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
          for (
            let i = 0;
            i < 30 && !document.querySelector('dialog[open][aria-labelledby="mark-read-title"]');
            i++
          ) {
            await new Promise((r) => setTimeout(r, 20));
          }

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
            panelBottom: Math.round(pr.bottom * 10) / 10,
            headerBottom: Math.round(hr.bottom * 10) / 10,
            navTop: Math.round(nav.getBoundingClientRect().top * 10) / 10,
            markReadHit,
            modalOpenedHistorical,
            focusRestoredToTrigger: document.activeElement === trigger,
          };
        })()`);

        expect(readMenuMetrics.articleOverflowX).toBe("hidden");
        expect(readMenuMetrics.articleOverflowY).toBe("hidden");
        expect(readMenuMetrics.isPopoverOpen).toBe(true);
        expect(readMenuMetrics.panelTop).toBeGreaterThanOrEqual(readMenuMetrics.headerBottom + 7.5);
        expect(readMenuMetrics.panelBottom).toBeLessThanOrEqual(readMenuMetrics.navTop - 7.5);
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
          await cdp.evaluate<string>("getComputedStyle(document.getElementById('main-content')).overflowY"),
        ).toBe("visible");

        await cdp.send("Emulation.setDeviceMetricsOverride", {
          width: 1280,
          height: 800,
          deviceScaleFactor: 2,
          mobile: false,
        });
        await new Promise((r) => setTimeout(r, 30));
        expect(
          await cdp.evaluate<string>("getComputedStyle(document.getElementById('main-content')).overflowY"),
        ).toBe("visible");
      } finally {
        await cdp?.close();
      }
    },
    90_000,
  );
});
