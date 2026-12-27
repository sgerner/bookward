import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { compile, parse } from "svelte/compiler";
import { render } from "svelte/server";
import { build, type Plugin, type Rollup } from "vite";
import { LIVE_STATUS_DEBOUNCE_MS, liveStatus } from "../live-status";
import {
  OPEN_BOOK_DETAILS,
  CdpBrowserSession,
  createTestBuildPlugins,
  resolveChromeBinary,
} from "./svelte-dom-test-harness";
import StatusRegion from "./StatusRegion.svelte";

type AstNode = {
  type?: string;
  name?: string;
  start?: number;
  end?: number;
  attributes?: Array<{
    type: string;
    name?: string;
    start?: number;
    end?: number;
    value?: true | Array<{ type?: string; data?: string }>;
  }>;
  [key: string]: unknown;
};

function extractTemplateMarkup(svelteSource: string): string {
  const ast = parse(svelteSource, { modern: true });
  const blocks = [ast.module, ast.instance, ast.css]
    .filter((block): block is NonNullable<typeof block> => Boolean(block))
    .sort((a, b) => b.start - a.start);
  let markup = svelteSource;
  for (const block of blocks) {
    markup = `${markup.slice(0, block.start)}${markup.slice(block.end)}`;
  }
  return markup.trim();
}

function readPageAst() {
  const pageSource = readFileSync(
    fileURLToPath(new URL("../../routes/+page.svelte", import.meta.url)),
    "utf8",
  );
  const readerFiles = [
    "./reader/SourcesView.svelte",
    "./reader/SettingsView.svelte",
    "./reader/ReadingHistoryPanel.svelte",
    "./reader/MarkReadModal.svelte",
    "./reader/LibrarrModal.svelte",
  ];
  const subMarkup = readerFiles
    .map((rel) =>
      extractTemplateMarkup(
        readFileSync(fileURLToPath(new URL(rel, import.meta.url)), "utf8"),
      ),
    )
    .join("\n");
  const source = `${pageSource}\n${subMarkup}`;
  const ast = parse(source, { modern: true });
  return { source, fragment: ast.fragment as unknown as AstNode };
}

function collectNodes(
  node: unknown,
  predicate: (candidate: AstNode, ancestors: AstNode[]) => boolean,
  ancestors: AstNode[] = [],
): Array<{ node: AstNode; ancestors: AstNode[] }> {
  if (!node || typeof node !== "object") return [];
  const record = node as AstNode;
  const found: Array<{ node: AstNode; ancestors: AstNode[] }> = [];

  if (predicate(record, ancestors)) {
    found.push({ node: record, ancestors });
  }

  const nextAncestors = record.type ? [...ancestors, record] : ancestors;
  for (const [key, value] of Object.entries(record)) {
    if (key === "attributes") continue;
    if (Array.isArray(value)) {
      for (const child of value) {
        found.push(...collectNodes(child, predicate, nextAncestors));
      }
    } else if (value && typeof value === "object") {
      found.push(...collectNodes(value, predicate, nextAncestors));
    }
  }
  return found;
}

function getAttrRaw(source: string, element: AstNode, attrName: string): string {
  const attr = element.attributes?.find(
    (item) => item.type === "Attribute" && item.name === attrName,
  );
  if (!attr || typeof attr.start !== "number" || typeof attr.end !== "number") {
    return "";
  }
  return source.slice(attr.start, attr.end);
}

describe("StatusRegion SSR markup", () => {
  it("renders a pre-mounted polite status region with suppressed initial mount text", () => {
    const { body } = render(StatusRegion, {
      props: { message: "Showing 8 recommendations." },
    });

    expect(body).toContain('role="status"');
    expect(body).toContain('aria-live="polite"');
    expect(body).toContain('aria-atomic="true"');
    expect(body).toContain('class="sr-only"');
    expect(body).not.toContain("Showing 8 recommendations.");
  });

  it("accepts a custom class while preserving ARIA status semantics", () => {
    const { body } = render(StatusRegion, {
      props: { message: "Copied to clipboard.", class: "text-xs" },
    });

    expect(body).toContain('class="text-xs"');
    expect(body).toContain('role="status"');
  });

  it("supports static role=alert with aria-live=assertive for WCAG ARIA19 error regions", () => {
    const { body } = render(StatusRegion, {
      props: { message: "Invalid date.", role: "alert" },
    });

    expect(body).toContain('role="alert"');
    expect(body).toContain('aria-live="assertive"');
    expect(body).toContain('aria-atomic="true"');
    expect(body).toContain('class="sr-only"');
    expect(body).not.toContain("Invalid date.");
  });
});

describe("StatusRegion liveStatus DOM action", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("keeps initial mount silent, debounces filter text updates, and flushes immediate updates to DOM textContent", () => {
    const node = { textContent: "" };
    const action = liveStatus(node, {
      message: "Showing 8 of more recommendations.",
      contextKey: "discover",
    });

    vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS * 2);
    expect(node.textContent).toBe("");

    action.update({
      message: "3 recommendations match these filters.",
      contextKey: "discover",
    });
    expect(node.textContent).toBe("");

    vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS);
    expect(node.textContent).toBe("3 recommendations match these filters.");

    action.update({
      message: "Showing 16 of more recommendations.",
      contextKey: "discover",
      immediate: true,
    });
    expect(node.textContent).toBe("Showing 16 of more recommendations.");

    action.destroy();
  });

  it("stays silent across view contextKey switches and outgoing paused transitions", () => {
    const node = { textContent: "" };
    const action = liveStatus(node, {
      message: "Showing 16 of more recommendations.",
      contextKey: "discover",
      immediate: true,
    });

    expect(node.textContent).toBe("");

    // Switching tabs changes contextKey while immediate may still be true from prior pagination
    action.update({
      message: "4 books on your shortlist.",
      contextKey: "saved",
      immediate: true,
    });
    vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS * 2);
    expect(node.textContent).toBe("");

    // Outgoing transition instance with paused=true never mutates live DOM textContent
    action.update({
      message: "No shortlist books match these filters.",
      contextKey: "saved",
      paused: true,
      immediate: true,
    });
    vi.advanceTimersByTime(LIVE_STATUS_DEBOUNCE_MS * 2);
    expect(node.textContent).toBe("");

    action.destroy();
  });

  it("mutates pre-mounted modal StatusRegion text asynchronously when announceOnMount is true", () => {
    const node = { textContent: "" };
    const action = liveStatus(node, {
      message: "Searching Librarr…",
      immediate: true,
      announceOnMount: true,
    });

    expect(node.textContent).toBe("");
    vi.advanceTimersByTime(0);
    expect(node.textContent).toBe("Searching Librarr…");

    action.update({
      message: "Found 2 audiobook results.",
      immediate: true,
      announceOnMount: true,
    });
    expect(node.textContent).toBe("Found 2 audiobook results.");

    // Dynamic debounceMs reconfiguration preserves live updates cleanly
    action.update({
      message: "Updated with custom debounce.",
      debounceMs: 120,
      announceOnMount: false,
    });
    vi.advanceTimersByTime(120);
    expect(node.textContent).toBe("Updated with custom debounce.");

    action.destroy();
  });

  it("clears DOM textContent to empty and re-populates identical Undo announcements when contextKey changes", () => {
    const mutations: string[] = [];
    let currentText = "";
    const node = {
      get textContent() {
        return currentText;
      },
      set textContent(value: string) {
        currentText = value;
        mutations.push(value);
      },
    };

    const action = liveStatus(node, {
      message: "",
      contextKey: undefined,
      immediate: true,
      announceOnMount: true,
    });
    expect(mutations).toEqual([]);

    action.update({
      message: "Book passed. Undo pass is available.",
      contextKey: "undo-101",
      immediate: true,
      announceOnMount: true,
    });
    expect(node.textContent).toBe("");
    vi.advanceTimersByTime(0);
    expect(node.textContent).toBe("Book passed. Undo pass is available.");

    mutations.length = 0;
    action.update({
      message: "Book passed. Undo pass is available.",
      contextKey: "undo-102",
      immediate: true,
      announceOnMount: true,
    });
    expect(node.textContent).toBe("");
    vi.advanceTimersByTime(0);
    expect(node.textContent).toBe("Book passed. Undo pass is available.");
    expect(mutations).toEqual([
      "",
      "Book passed. Undo pass is available.",
    ]);

    action.destroy();
  });
});

describe("+page.svelte live region and alert wiring", () => {
  it("hoists recommendation and Reading History StatusRegions to persistent shell level outside activeView branches", () => {
    const { source, fragment } = readPageAst();
    const snippets = collectNodes(
      fragment,
      (node) => node.type === "SnippetBlock",
    );
    const recommendationSnippet = snippets.find(({ node }) =>
      source.slice(node.start ?? 0, (node.start ?? 0) + 80).includes("recommendationView"),
    );
    expect(recommendationSnippet).toBeDefined();

    const snippetStatusRegions = collectNodes(
      recommendationSnippet!.node,
      (node) => node.type === "Component" && node.name === "StatusRegion",
    );
    expect(snippetStatusRegions).toHaveLength(0);

    const shellRecRegions = collectNodes(
      fragment,
      (node) =>
        node.type === "Component" &&
        node.name === "StatusRegion" &&
        getAttrRaw(source, node, "message").includes("shellRecommendationStatus.message"),
    );
    expect(shellRecRegions).toHaveLength(1);
    expect(getAttrRaw(source, shellRecRegions[0].node, "contextKey")).toContain("activeView");
    expect(getAttrRaw(source, shellRecRegions[0].node, "announceOnMount")).toContain(
      "shellRecommendationStatus.loading",
    );
    expect(
      shellRecRegions[0].ancestors.some(
        (ancestor) => ancestor.type === "IfBlock" || ancestor.type === "SnippetBlock",
      ),
    ).toBe(false);

    const shellReadHistoryRegions = collectNodes(
      fragment,
      (node) =>
        node.type === "Component" &&
        node.name === "StatusRegion" &&
        getAttrRaw(source, node, "message").includes("readingHistoryStatusMessage"),
    );
    expect(shellReadHistoryRegions).toHaveLength(1);
    expect(getAttrRaw(source, shellReadHistoryRegions[0].node, "contextKey")).toContain(
      "decisions-read",
    );
    expect(getAttrRaw(source, shellReadHistoryRegions[0].node, "announceOnMount")).toContain(
      "Loading your read books…",
    );
    expect(
      shellReadHistoryRegions[0].ancestors.some(
        (ancestor) => ancestor.type === "IfBlock" || ancestor.type === "SnippetBlock",
      ),
    ).toBe(false);

    // No raw role="status" or aria-live elements inside recommendationView
    const rawLiveNodes = collectNodes(
      recommendationSnippet!.node,
      (node) =>
        node.type === "RegularElement" &&
        Boolean(
          getAttrRaw(source, node, "role").includes("status") ||
            getAttrRaw(source, node, "aria-live"),
        ),
    );
    expect(rawLiveNodes).toHaveLength(0);
  });

  it("pre-mounts persistent loading and alert StatusRegions in #backup-recovery outside {#if backupStatus}", () => {
    const { source, fragment } = readPageAst();
    const backupSections = collectNodes(
      fragment,
      (node) =>
        node.type === "RegularElement" &&
        node.name === "section" &&
        getAttrRaw(source, node, "id").includes("backup-recovery"),
    );
    expect(backupSections).toHaveLength(1);

    const backupStatusRegions = collectNodes(
      backupSections[0].node,
      (node) => node.type === "Component" && node.name === "StatusRegion",
    );
    expect(backupStatusRegions).toHaveLength(2);

    for (const region of backupStatusRegions) {
      expect(getAttrRaw(source, region.node, "announceOnMount")).toBeTruthy();
      const insideBackupIf = region.ancestors.some(
        (ancestor) =>
          ancestor.type === "IfBlock" &&
          source.slice(ancestor.start ?? 0, (ancestor.start ?? 0) + 40).includes("backupStatus"),
      );
      expect(insideBackupIf).toBe(false);
    }

    const loadingRegion = backupStatusRegions.find(({ node }) =>
      getAttrRaw(source, node, "message").includes("Loading backup status…"),
    );
    const errorAlertRegion = backupStatusRegions.find(({ node }) =>
      getAttrRaw(source, node, "role").includes("alert"),
    );
    expect(loadingRegion).toBeDefined();
    expect(errorAlertRegion).toBeDefined();
    expect(getAttrRaw(source, errorAlertRegion!.node, "message")).toContain(
      "restoreFenceDetail",
    );
  });

  it("routes Librarr modal status updates through StatusRegion without conditional role=status elements", () => {
    const { source, fragment } = readPageAst();
    const dialogs = collectNodes(
      fragment,
      (node) =>
        (node.type === "RegularElement" && node.name === "dialog") ||
        (node.type === "Component" && node.name === "ModalDialog"),
    );
    const librarrDialog = dialogs.find(
      ({ node }) =>
        getAttrRaw(source, node, "aria-labelledby").includes("librarr-search-title") ||
        getAttrRaw(source, node, "ariaLabelledby").includes("librarr-search-title"),
    );
    expect(librarrDialog).toBeDefined();

    const modalStatusRegions = collectNodes(
      librarrDialog!.node,
      (node) => node.type === "Component" && node.name === "StatusRegion",
    );
    expect(modalStatusRegions.length).toBeGreaterThanOrEqual(2);

    const rawModalStatuses = collectNodes(
      librarrDialog!.node,
      (node) =>
        node.type === "RegularElement" &&
        Boolean(
          getAttrRaw(source, node, "role").includes("status") ||
            getAttrRaw(source, node, "aria-live"),
        ),
    );
    expect(rawModalStatuses).toHaveLength(0);
  });

  it("keeps revealedApiToken outside all live regions and pre-mounts copy feedback StatusRegion", () => {
    const { source, fragment } = readPageAst();
    const codeElements = collectNodes(
      fragment,
      (node) =>
        node.type === "RegularElement" &&
        node.name === "code" &&
        source.slice(node.start ?? 0, node.end ?? 0).includes("revealedApiToken"),
    );
    expect(codeElements).toHaveLength(1);

    const liveAncestors = codeElements[0].ancestors.filter(
      (ancestor) =>
        (ancestor.type === "RegularElement" &&
          (getAttrRaw(source, ancestor, "role").includes("alert") ||
            getAttrRaw(source, ancestor, "role").includes("status") ||
            Boolean(getAttrRaw(source, ancestor, "aria-live")))) ||
        (ancestor.type === "Component" &&
          (ancestor.name === "StatusRegion" || ancestor.name === "InlineAlert")),
    );
    expect(liveAncestors).toHaveLength(0);

    // Copy status region is pre-mounted outside `{#if revealedApiToken}`
    const copyStatusRegions = collectNodes(
      fragment,
      (node) =>
        node.type === "Component" &&
        node.name === "StatusRegion" &&
        getAttrRaw(source, node, "message").includes("apiTokenCopyStatus"),
    );
    expect(copyStatusRegions).toHaveLength(1);
    const revealedIfAncestors = copyStatusRegions[0].ancestors.filter(
      (ancestor) =>
        ancestor.type === "IfBlock" &&
        source.slice(ancestor.start ?? 0, (ancestor.start ?? 0) + 40).includes("revealedApiToken"),
    );
    expect(revealedIfAncestors).toHaveLength(0);
  });

  it("uses InlineAlert size props rather than conflicting padding or font-size class overrides", () => {
    const { source, fragment } = readPageAst();
    const alerts = collectNodes(
      fragment,
      (node) => node.type === "Component" && node.name === "InlineAlert",
    );
    expect(alerts.length).toBeGreaterThanOrEqual(5);

    for (const { node } of alerts) {
      const classAttr = getAttrRaw(source, node, "class");
      expect(classAttr).not.toMatch(/\bp-\d+\b/);
      expect(classAttr).not.toMatch(/\btext-(xs|sm|base|lg)\b/);
    }
  });

  it("compiles StatusRegion cleanly in client runes mode and leaves zero raw static role=status elements in +page.svelte", () => {
    const componentSource = readFileSync(
      fileURLToPath(new URL("./StatusRegion.svelte", import.meta.url)),
      "utf8",
    );
    const compiled = compile(componentSource, {
      filename: "StatusRegion.svelte",
      generate: "client",
      runes: true,
    });
    expect(compiled.warnings).toEqual([]);
    expect(compiled.js.code).toContain("liveStatus");
    expect(compiled.js.code).toContain("contextKey");
    expect(compiled.js.code).toContain("paused");

    const { source, fragment } = readPageAst();
    const allStatusRegions = collectNodes(
      fragment,
      (node) => node.type === "Component" && node.name === "StatusRegion",
    );
    expect(allStatusRegions.length).toBeGreaterThanOrEqual(9);
    for (const { ancestors } of allStatusRegions) {
      expect(
        ancestors.some(
          (ancestor) => ancestor.type === "RegularElement" && ancestor.name === "details",
        ),
      ).toBe(false);
    }

    const sourcePreviewRegions = allStatusRegions.filter(({ node }) =>
      getAttrRaw(source, node, "message").includes("sourcePreview"),
    );
    expect(sourcePreviewRegions).toHaveLength(1);
    expect(getAttrRaw(source, sourcePreviewRegions[0].node, "paused")).toContain(
      'activeView !== "sources"',
    );
    expect(
      sourcePreviewRegions[0].ancestors.some((ancestor) => ancestor.type === "KeyBlock"),
    ).toBe(false);

    const toastLiveNodes = collectNodes(
      fragment,
      (node) =>
        node.type === "RegularElement" &&
        (getAttrRaw(source, node, "role").includes("formIsError") ||
          getAttrRaw(source, node, "aria-live").includes("formIsError")),
    );
    expect(toastLiveNodes).toHaveLength(0);

    const transientNoticeRegions = allStatusRegions.filter(({ node }) =>
      getAttrRaw(source, node, "message").includes("transientNotice"),
    );
    expect(transientNoticeRegions).toHaveLength(2);
    for (const region of transientNoticeRegions) {
      expect(getAttrRaw(source, region.node, "contextKey")).toContain(
        "transientNotice.id",
      );
      expect(getAttrRaw(source, region.node, "announceOnMount")).toBeTruthy();
      expect(
        region.ancestors.some((ancestor) => ancestor.type === "IfBlock"),
      ).toBe(false);
    }
    expect(
      transientNoticeRegions.filter(({ node }) =>
        getAttrRaw(source, node, "role").includes("alert"),
      ),
    ).toHaveLength(1);

    const rawStatusElements = collectNodes(
      fragment,
      (node) => {
        if (node.type !== "RegularElement") return false;
        const roleAttr = getAttrRaw(source, node, "role");
        const ariaLiveAttr = getAttrRaw(source, node, "aria-live");
        return roleAttr.includes("status") || Boolean(ariaLiveAttr);
      },
    );
    expect(rawStatusElements).toHaveLength(0);
  });

  it("wires Undo StatusRegion with formatUndoBannerStatus and contextKey alongside focus handoff markers", () => {
    const { source, fragment } = readPageAst();
    const undoStatusRegions = collectNodes(
      fragment,
      (node) =>
        node.type === "Component" &&
        node.name === "StatusRegion" &&
        getAttrRaw(source, node, "message").includes("formatUndoBannerStatus(undoBanner)"),
    );
    expect(undoStatusRegions).toHaveLength(1);
    expect(getAttrRaw(source, undoStatusRegions[0].node, "contextKey")).toContain(
      "undoBanner?.key",
    );
    expect(
      undoStatusRegions[0].ancestors.some((ancestor) => ancestor.type === "IfBlock"),
    ).toBe(false);

    const viewHeadings = collectNodes(
      fragment,
      (node) =>
        node.type === "RegularElement" &&
        node.name === "h1" &&
        Boolean(getAttrRaw(source, node, "data-view-heading")),
    );
    expect(viewHeadings.length).toBeGreaterThanOrEqual(3);
    for (const { node } of viewHeadings) {
      expect(getAttrRaw(source, node, "tabindex")).toContain("-1");
    }

    const bookCards = collectNodes(
      fragment,
      (node) =>
        node.type === "RegularElement" &&
        node.name === "article" &&
        Boolean(getAttrRaw(source, node, "data-book-card")),
    );
    expect(bookCards).toHaveLength(1);

    const cardActionButtons = collectNodes(
      bookCards[0].node,
      (node) =>
        node.type === "RegularElement" &&
        node.name === "button" &&
        Boolean(getAttrRaw(source, node, "data-card-action")),
    );
    expect(cardActionButtons.length).toBeGreaterThanOrEqual(9);

    const markReadDialogs = collectNodes(
      fragment,
      (node) =>
        node.type === "Component" &&
        node.name === "ModalDialog" &&
        getAttrRaw(source, node, "ariaLabelledby").includes("mark-read-title"),
    );
    expect(markReadDialogs).toHaveLength(1);
    expect(getAttrRaw(source, markReadDialogs[0].node, "fallback")).toContain(
      "resolveMarkReadFallback",
    );
  });
});

const PROJECT_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");
const ROUTES_DIR = join(PROJECT_ROOT, "src/routes");

async function buildTriagePageBundle(): Promise<{ js: string; css: string }> {
  resolveChromeBinary();
  const virtualEntryId = "\0virtual:triage-focus-entry.svelte.ts";
  const virtualPageStateId = "\0virtual:triage-app-state.svelte.js";
  const virtualFormsId = "\0virtual:triage-app-forms.js";
  const virtualNavId = "\0virtual:triage-app-navigation.js";

  const virtualKitPlugin: Plugin = {
    name: "virtual-triage-focus-kit-shims",
    resolveId(id) {
      if (id === "virtual:triage-focus-entry.svelte.ts") return virtualEntryId;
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
            window.__refreshAllCount = (window.__refreshAllCount || 0) + 1;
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
            const onSubmit = async (event) => {
              event.preventDefault();
              if (typeof submit !== 'function') return;
              const actionUrl = new URL(formElement.getAttribute('action') || window.location.href, window.location.href);
              const formData = new FormData(formElement);
              const submitter = event.submitter ?? null;
              const callback = submit({
                action: actionUrl,
                formData,
                formElement,
                controller: new AbortController(),
                submitter,
                cancel: () => {},
              });
              if (typeof callback !== 'function') return;
              const result = await window.__triageServerDispatch(actionUrl, formData);
              await callback({
                action: actionUrl,
                formData,
                formElement,
                result,
                update: async () => {
                  if (typeof result.__commitServerData === 'function') {
                    result.__commitServerData();
                  }
                  if (result.type === 'success' || result.type === 'failure') {
                    window.__setPageForm(result.data ?? null);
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
          import { flushSync, mount, unmount } from 'svelte';
          import { setHarnessUrl } from '$app/state';
          import '${join(ROUTES_DIR, "layout.css")}';
          import HomePage from '${join(ROUTES_DIR, "+page.svelte")}';

          const makeBook = (id, title, status) => ({
            id,
            title,
            author: 'Author ' + id,
            status,
            score: 94.5 - id * 0.1,
            genres: ['Science Fiction'],
            synopsis: 'A crisp novel used to test triage keyboard focus handoff.',
            reason: 'Matches your high-rated speculative fiction shelf.',
            cover_url: '',
            recommendation_run_id: 'run-triage-1',
          });

          const state = $state({
            data: {
              user: { id: 1, username: 'reader', role: 'member', profile_id: 'default', must_change_password: false },
              recommendation_run_id: 'run-triage-1',
              books: [
                makeBook(101, 'Book Alpha', 'recommended'),
                makeBook(102, 'Book Beta', 'recommended'),
                makeBook(103, 'Book Gamma', 'recommended'),
                makeBook(201, 'Saved Delta', 'saved'),
                makeBook(202, 'Saved Epsilon', 'saved'),
              ],
              recommendations_has_more: false,
              recommendation_genres: ['Science Fiction'],
              decisions: [
                makeBook(301, 'Deferred Zeta', 'maybe_later'),
              ],
              decisions_has_more: false,
              decision_genres: ['Science Fiction'],
              history: [],
              readCount: 12,
              backupStatus: null,
              digestReview: { requested: false, ids: [], books: [] },
              sources: [],
              profile: {
                goodreads_url: '',
                default_source_enabled: 1,
                librar_url: 'https://librarr.example.org',
                librar_connected: 1,
                librarr_url: 'https://librarr.example.org',
                librarr_api_key_set: true,
                librarr_media_type: 'audiobook',
                embedding_backend: 'local',
                embedding_model: '',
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
                llm_rerank: {
                  enabled: false,
                  provider: '',
                  api_url: '',
                  model: '',
                  api_key_set: false,
                },
                api_tokens: [],
              },
            },
            form: null,
          });

          let decisionSeq = 9000;
          let mockServerSources = [];
          const previousStatuses = new Map();
          const importedWaitlistScopes = new Set();
          window.__failNextAction = false;
          window.__skipServerSyncOnImport = false;
          window.__librarrWaitlistCalls = [];
          window.__refreshAllCount = 0;
          window.__setPageForm = (nextForm) => {
            flushSync(() => {
              state.form = nextForm;
            });
          };

          const syncServerBookStatus = (id, nextStatus) => {
            flushSync(() => {
              state.data = {
                ...state.data,
                books: state.data.books.map((book) =>
                  book.id === id ? { ...book, status: nextStatus } : book,
                ),
                decisions: state.data.decisions.map((book) =>
                  book.id === id ? { ...book, status: nextStatus } : book,
                ),
              };
            });
          };

          window.__triageServerDispatch = async (actionUrl, formData) => {
            await new Promise((r) => setTimeout(r, 5));
            if (window.__failNextAction) {
              window.__failNextAction = false;
              return { type: 'failure', status: 500, data: { message: 'Simulated server failure.', error: true } };
            }
            const act = decodeURIComponent(actionUrl.search);
            if (act.includes('/decide')) {
              const id = Number(formData.get('id'));
              const status = String(formData.get('status') || '');
              const current = state.data.books.find((b) => b.id === id) || state.data.decisions.find((b) => b.id === id);
              const prevStatus = current ? current.status : 'recommended';
              const labelMap = {
                saved: { message: 'Book saved to your shortlist.', undo_label: 'shortlist' },
                rejected: { message: 'Book passed.', undo_label: 'pass' },
                maybe_later: { message: 'Saved for maybe later.', undo_label: 'maybe later' },
                recommended: { message: 'Book returned to Discover.', undo_label: 'return to Discover' },
              };
              const meta = labelMap[status] || { message: 'Decision saved.', undo_label: 'decision' };
              decisionSeq += 1;
              const undoId = decisionSeq;
              return {
                type: 'success',
                status: 200,
                __commitServerData: () => {
                  previousStatuses.set(id, prevStatus);
                  syncServerBookStatus(id, status);
                },
                data: {
                  id,
                  message: meta.message,
                  undo_id: undoId,
                  undo_label: meta.undo_label,
                },
              };
            }
            if (act.includes('/undoDecision')) {
              const ids = formData.getAll('id').map((rawId) => Number(rawId));
              return {
                type: 'success',
                status: 200,
                __commitServerData: () => {
                  for (const id of ids) {
                    syncServerBookStatus(id, previousStatuses.get(id) || 'recommended');
                  }
                },
                data: { message: 'Undid last decision.' },
              };
            }
            if (act.includes('/markRead')) {
              const id = Number(formData.get('id'));
              return {
                type: 'success',
                status: 200,
                __commitServerData: () => {
                  syncServerBookStatus(id, 'read');
                },
                data: { message: 'Marked as read.' },
              };
            }
            if (act.includes('/importLibrar')) {
              const id = Number(formData.get('id'));
              const mediaType = String(
                formData.get('media_type') ||
                  state.data.profile.librarr_media_type ||
                  'audiobook',
              );
              const scopeKey = id + ':' + mediaType;
              const duplicate = importedWaitlistScopes.has(scopeKey);
              importedWaitlistScopes.add(scopeKey);
              window.__librarrWaitlistCalls.push({
                id,
                mediaType,
                runId: String(formData.get('run_id') || ''),
                duplicate,
              });
              const message = duplicate
                ? 'Book is already on the Librarr wishlist for this format.'
                : 'Book added to the Librarr wishlist.';
              return {
                type: 'success',
                status: 200,
                __commitServerData: () => {
                  if (!window.__skipServerSyncOnImport) {
                    syncServerBookStatus(id, 'imported');
                  }
                },
                data: {
                  message,
                  delta: { books: [{ id, status: 'imported' }] },
                },
              };
            }
            if (act.includes('/configureSourceFilters')) {
              const id = Number(formData.get('id'));
              const parseList = (raw) =>
                String(raw || '')
                  .split(',')
                  .map((item) => item.trim())
                  .filter(Boolean);
              const filters = {
                include_genres: parseList(formData.get('includeGenres')),
                exclude_genres: parseList(formData.get('excludeGenres')),
              };
              const engineCasefoldWords = (value) =>
                String(value || '')
                  .normalize('NFKC')
                  .replace(/\\u00df|\\u1e9e/g, 'ss')
                  .toLowerCase()
                  .match(/[\\p{L}\\p{N}_]+/gu) || [];
              const enginePhraseMatch = (wanted, available) => {
                const w = engineCasefoldWords(wanted);
                const a = engineCasefoldWords(available);
                if (!w.length || !a.length || w.length > a.length) return false;
                for (let i = 0; i <= a.length - w.length; i += 1) {
                  if (w.every((word, idx) => a[i + idx] === word)) return true;
                }
                return false;
              };
              const nextSources = mockServerSources.map((src) =>
                src.id === id ? { ...src, filters } : src,
              );
              const evalEligible = (book) => {
                const src = nextSources.find((s) => s.id === book.source_id);
                if (!src) return true;
                if (!src.enabled) return false;
                const inc = src.filters?.include_genres || [];
                const exc = src.filters?.exclude_genres || [];
                if (!inc.length && !exc.length) return true;
                const genres = (book.genres || []).filter((g) => String(g || '').trim());
                if (!genres.length) return inc.length === 0;
                if (inc.length && !inc.some((w) => genres.some((g) => enginePhraseMatch(w, g)))) {
                  return false;
                }
                if (exc.length && exc.some((b) => genres.some((g) => enginePhraseMatch(b, g)))) {
                  return false;
                }
                return true;
              };
              mockServerSources = nextSources;
              const allTracked = [...state.data.books, ...state.data.decisions];
              const candidateEligibility = allTracked.map((book) => ({
                id: book.id,
                source_id: book.source_id ?? null,
                source_name: book.source_name ?? null,
                source_enabled: book.source_enabled !== false,
                source_filter_eligible: evalEligible(book),
                quality_status: book.quality_status === undefined ? 'accepted' : book.quality_status,
              }));
              return {
                type: 'success',
                status: 200,
                data: {
                  message: 'Source filters updated.',
                  delta: {
                    sourcePatch: {
                      id,
                      filters,
                    },
                    candidateEligibility,
                  },
                },
              };
            }
            return { type: 'success', status: 200, data: {} };
          };

          let mountedApp = null;
          window.__mountTriageApp = (url = 'http://bookward.test/', dataPatch = {}) => {
            if (mountedApp) {
              unmount(mountedApp);
              mountedApp = null;
            }
            importedWaitlistScopes.clear();
            window.__librarrWaitlistCalls = [];
            window.__refreshAllCount = 0;
            const target = document.getElementById('app');
            target.innerHTML = '';
            flushSync(() => {
              state.form = null;
              if (dataPatch && Object.keys(dataPatch).length > 0) {
                state.data = {
                  ...state.data,
                  ...dataPatch,
                  profile: dataPatch.profile
                    ? { ...state.data.profile, ...dataPatch.profile }
                    : state.data.profile,
                };
              }
            });
            window.history.replaceState({}, '', url);
            setHarnessUrl(url);
            flushSync(() => {
              mountedApp = mount(HomePage, { target, props: state });
            });
          };

          window.__mountHistoryRestorationApp = () => {
            if (mountedApp) {
              unmount(mountedApp);
              mountedApp = null;
            }
            const target = document.getElementById('app');
            target.innerHTML = '';
            previousStatuses.clear();
            window.__failNextAction = false;
            const makeHistoryBook = (id, title, status, overrides = {}) => ({
              ...makeBook(id, title, status),
              source_id: 11,
              source_name: 'Speculative Wire',
              source_enabled: true,
              source_filter_eligible: true,
              quality_status: 'accepted',
              ...overrides,
            });
            flushSync(() => {
              state.form = null;
              state.data = {
                ...state.data,
                books: [],
                decisions: [
                  makeHistoryBook(501, 'Passed Hard Sci-Fi', 'rejected', {
                    genres: ['Hard Science Fiction'],
                  }),
                  makeHistoryBook(502, 'Passed Space Opera', 'rejected', {
                    genres: ['Space Opera', 'Science Fiction'],
                  }),
                  makeHistoryBook(503, 'Passed Disabled Feed', 'rejected', {
                    source_id: 12,
                    source_name: 'Paused Wire',
                    source_enabled: false,
                    genres: ['Science Fiction'],
                  }),
                  makeHistoryBook(504, 'Passed Unaudited', 'rejected', {
                    quality_status: null,
                    genres: ['Science Fiction'],
                  }),
                  makeHistoryBook(505, 'Passed Cosmic Horror', 'rejected', {
                    source_filter_eligible: false,
                    genres: ['Cosmic Horror', 'Science Fiction'],
                  }),
                  makeHistoryBook(506, 'Deferred Untagged', 'maybe_later', {
                    source_filter_eligible: false,
                    genres: [],
                  }),
                  makeHistoryBook(507, 'Passed Berliner Straße', 'rejected', {
                    source_filter_eligible: true,
                    genres: ['Historische Straße'],
                  }),
                ],
                sources: [
                  {
                    id: 11,
                    name: 'Speculative Wire',
                    label: 'Speculative Wire',
                    url: 'https://feeds.example.org/speculative.xml',
                    kind: 'rss',
                    enabled: 1,
                    is_default: 0,
                    is_custom: false,
                    lifecycle: 'ongoing',
                    weight: 1,
                    last_status: 'ok',
                    last_scanned_at: '2026-05-01T00:00:00Z',
                    last_attempted_at: '2026-05-01T00:00:00Z',
                    filters: {
                      include_genres: ['Science Fiction', 'Strasse'],
                      exclude_genres: ['Horror'],
                    },
                  },
                  {
                    id: 12,
                    name: 'Paused Wire',
                    label: 'Paused Wire',
                    url: 'https://feeds.example.org/paused.xml',
                    kind: 'rss',
                    enabled: 0,
                    is_default: 0,
                    is_custom: false,
                    lifecycle: 'ongoing',
                    weight: 1,
                    last_status: 'ok',
                    last_scanned_at: '2026-05-01T00:00:00Z',
                    last_attempted_at: '2026-05-01T00:00:00Z',
                    filters: {
                      include_genres: [],
                      exclude_genres: [],
                    },
                  },
                ],
              };
              mockServerSources = state.data.sources.map((src) => ({ ...src }));
            });
            setHarnessUrl('http://bookward.test/?view=decisions');
            flushSync(() => {
              mountedApp = mount(HomePage, { target, props: state });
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
      rollupOptions: {
        input: "virtual:triage-focus-entry.svelte.ts",
        output: {
          format: "iife",
          name: "__TriageFocusBundle",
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

describe("triage focus handoff and Undo StatusRegion in headless Chromium", () => {
  let browser: CdpBrowserSession;
  let bundle: { js: string; css: string };

  beforeAll(async () => {
    bundle = await buildTriagePageBundle();
    browser = await CdpBrowserSession.launch({ width: 1280, height: 900 });
  }, 60_000);

  afterAll(async () => {
    await browser?.close();
  });

  it("restores deterministic focus across triage, Mark Read, Waitlist import, and Undo flows while announcing consecutive identical Pass decisions", async () => {
    await browser.loadBundle(bundle);

    const report = await browser.evaluate<{
      afterFirstPassFocus: string;
      firstUndoStatus: string;
      afterSecondPassFocus: string;
      secondPassMutations: string[];
      afterFailedUndoFocus: string;
      afterSuccessUndoFocus: string;
      afterMarkReadCancelFocus: string;
      afterMarkReadSubmitFocus: string;
      afterLastDiscoverCardFocus: string;
      afterWaitlistImportFocus: string;
      afterShortlistMarkReadCancelFocus: string;
      afterShortlistMarkReadSubmitFocus: string;
      afterHistoryRestoreFocus: string;
      historyRestoreUndoStatus: string;
    }>(`(async () => {
      window.__mountTriageApp();
      const wait = (ms = 20) => new Promise((r) => setTimeout(r, ms));
      const waitFor = async (predicate, label = 'condition', timeoutMs = 1500) => {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
          if (predicate()) return;
          await wait(10);
        }
        throw new Error('Timed out waiting for ' + label + ' (focus=' + describeFocus() + ')');
      };
      await wait(20);

      const describeFocus = () => {
        const el = document.activeElement;
        if (!el || el === document.body) return 'BODY';
        const card = el.closest('[data-book-card]');
        const cardPart = card ? 'card:' + card.getAttribute('data-book-card') + ':' : '';
        if (el.hasAttribute('data-view-heading')) {
          return 'heading:' + (el.textContent || '').trim();
        }
        if (el.hasAttribute('data-undo-button')) {
          return 'undo:' + el.getAttribute('data-undo-button');
        }
        if (
          el.hasAttribute('data-read-menu-trigger') ||
          (el.getAttribute('aria-controls') || '').startsWith('read-menu-panel-')
        ) {
          return cardPart + 'read-menu-trigger';
        }
        if (el.hasAttribute('data-card-action')) {
          return cardPart + el.getAttribute('data-card-action');
        }
        return el.tagName + ':' + (el.getAttribute('aria-label') || '');
      };

      // Locate the pre-mounted Undo StatusRegion right after the transient notice node inside #main-content
      const mainLiveRegions = Array.from(document.querySelectorAll('#main-content [role="status"], #main-content [role="alert"]'));
      const undoLiveRegion = mainLiveRegions[1];
      const undoMutations = [];
      const observer = new MutationObserver(() => {
        undoMutations.push(undoLiveRegion.textContent ?? '');
      });
      observer.observe(undoLiveRegion, { childList: true, characterData: true, subtree: true });

      // 1. Pass Book 101 -> focus hands off to Pass on Book 102 and announces Undo pass
      const pass101 = document.querySelector('[data-book-card="101"] [data-card-action="pass"]');
      pass101.focus();
      pass101.click();
      await waitFor(() => undoLiveRegion.textContent === 'Book passed. Undo pass is available.');
      const afterFirstPassFocus = describeFocus();
      const firstUndoStatus = undoLiveRegion.textContent ?? '';

      // 2. Consecutive Pass on Book 102 -> focus hands off to Pass on Book 103 and re-announces identical message
      undoMutations.length = 0;
      const pass102 = document.activeElement;
      pass102.click();
      await waitFor(() => undoMutations.length >= 2);
      const afterSecondPassFocus = describeFocus();
      const secondPassMutations = [...undoMutations];

      // 3. Undo failure rollback -> restores focus to re-enabled Undo button instead of BODY
      const undoBtn = document.querySelector('[data-undo-button="undo-9002"]');
      undoBtn.focus();
      window.__failNextAction = true;
      undoBtn.click();
      await waitFor(
        () =>
          mainLiveRegions[0].textContent === 'Simulated server failure.' &&
          !undoBtn.disabled &&
          describeFocus() === 'undo:undo-9002',
        'failed undo rollback',
      );
      const afterFailedUndoFocus = describeFocus();

      // 4. Undo success -> restores Book 102 and focuses its primary Shortlist button
      const undoBtnRetry = document.activeElement;
      undoBtnRetry.click();
      await waitFor(() => !document.querySelector('[data-undo-button="undo-9002"]'));
      await wait(15);
      const afterSuccessUndoFocus = describeFocus();

      // 5. Discover More options -> Mark Read cancel -> restores More options trigger on Book 102
      const menuTrigger102 = document.querySelector('button[aria-controls="read-menu-panel-102"]');
      menuTrigger102.focus();
      menuTrigger102.click();
      await waitFor(() => Boolean(document.querySelector('#read-menu-panel-102:not([hidden]) button')));
      const popoverMarkReadBtn = document.querySelector('#read-menu-panel-102:not([hidden]) button');
      popoverMarkReadBtn.focus();
      popoverMarkReadBtn.click();
      await waitFor(() => Boolean(document.querySelector('dialog [data-modal-initial-focus]')));
      const closeModalBtn = document.querySelector('dialog [data-modal-initial-focus]');
      closeModalBtn.click();
      await waitFor(() => !document.querySelector('dialog'));
      const afterMarkReadCancelFocus = describeFocus();

      // 6. Discover More options -> Mark Read submit -> hands focus to primary action on Book 103
      const menuTriggerAgain = document.activeElement;
      menuTriggerAgain.click();
      await waitFor(() => Boolean(document.querySelector('#read-menu-panel-102:not([hidden]) button')));
      const popoverMarkReadAgain = document.querySelector('#read-menu-panel-102:not([hidden]) button');
      popoverMarkReadAgain.focus();
      popoverMarkReadAgain.click();
      await waitFor(() => Boolean(document.querySelector('dialog form button[type="submit"]')));
      const markReadSubmit = document.querySelector('dialog form button[type="submit"]');
      markReadSubmit.focus();
      markReadSubmit.click();
      await waitFor(() => !document.querySelector('dialog'));
      await wait(15);
      const afterMarkReadSubmitFocus = describeFocus();

      // 7. Triage last remaining Discover card (Book 103) -> hands focus to [data-view-heading]
      const save103 = document.activeElement;
      save103.click();
      await waitFor(() => describeFocus().startsWith('heading:'));
      const afterLastDiscoverCardFocus = describeFocus();

      // 8. Switch to Shortlist -> Waitlist import on Book 201 keeps focus on Book 201's remaining primary action
      const shortlistNav = Array.from(document.querySelectorAll('button')).find(
        (btn) => (btn.textContent || '').includes('Shortlist'),
      );
      shortlistNav.click();
      await waitFor(() => Boolean(document.querySelector('[data-book-card="201"]')));
      ${OPEN_BOOK_DETAILS}
      await openDetails(201);
      const import201 = document.querySelector('[data-book-card="201"] [data-card-action="import"]');
      import201.focus();
      import201.click();
      await waitFor(() => !document.querySelector('[data-book-card="201"] [data-card-action="import"]'));
      await wait(15);
      const afterWaitlistImportFocus = describeFocus();

      // 9. Shortlist Mark Read cancel -> restores Shortlist card's Mark Read button
      const markRead201 = document.activeElement;
      markRead201.click();
      await waitFor(() => Boolean(document.querySelector('dialog [data-modal-initial-focus]')));
      document.querySelector('dialog [data-modal-initial-focus]').click();
      await waitFor(() => !document.querySelector('dialog'));
      const afterShortlistMarkReadCancelFocus = describeFocus();

      // 10. Shortlist Mark Read submit -> hands focus to Mark Read on the next Shortlist card
      document.activeElement.click();
      await waitFor(() => Boolean(document.querySelector('dialog form button[type="submit"]')));
      const shortlistMarkReadSubmit = document.querySelector('dialog form button[type="submit"]');
      shortlistMarkReadSubmit.focus();
      shortlistMarkReadSubmit.click();
      await waitFor(() => !document.querySelector('dialog'));
      await wait(15);
      const afterShortlistMarkReadSubmitFocus = describeFocus();

      // 11. Switch to History -> Return to Discover hands focus to next History card and announces Undo
      const historyNav = Array.from(document.querySelectorAll('button')).find(
        (btn) => (btn.textContent || '').includes('History'),
      );
      historyNav.click();
      await waitFor(() => Boolean(document.querySelector('[data-book-card="101"] [data-card-action="restore"]')));
      const restore101 = document.querySelector('[data-book-card="101"] [data-card-action="restore"]');
      restore101.focus();
      restore101.click();
      await waitFor(
        () => undoLiveRegion.textContent === 'Book returned to Discover. Undo return to Discover is available.',
        'history restore undo status',
      );
      const afterHistoryRestoreFocus = describeFocus();
      const historyRestoreUndoStatus = undoLiveRegion.textContent ?? '';

      observer.disconnect();
      return {
        afterFirstPassFocus,
        firstUndoStatus,
        afterSecondPassFocus,
        secondPassMutations,
        afterFailedUndoFocus,
        afterSuccessUndoFocus,
        afterMarkReadCancelFocus,
        afterMarkReadSubmitFocus,
        afterLastDiscoverCardFocus,
        afterWaitlistImportFocus,
        afterShortlistMarkReadCancelFocus,
        afterShortlistMarkReadSubmitFocus,
        afterHistoryRestoreFocus,
        historyRestoreUndoStatus,
      };
    })()`);

    expect(report.afterFirstPassFocus).toBe("card:102:pass");
    expect(report.firstUndoStatus).toBe("Book passed. Undo pass is available.");
    expect(report.afterSecondPassFocus).toBe("card:103:pass");
    expect(report.secondPassMutations).toEqual([
      "",
      "Book passed. Undo pass is available.",
    ]);
    expect(report.afterFailedUndoFocus).toBe("undo:undo-9002");
    expect(report.afterSuccessUndoFocus).toBe("card:102:save");
    expect(report.afterMarkReadCancelFocus).toBe("card:102:read-menu-trigger");
    expect(report.afterMarkReadSubmitFocus).toBe("card:103:save");
    expect(report.afterLastDiscoverCardFocus).toBe("heading:Find your next favorite.");
    expect(report.afterWaitlistImportFocus).toBe("card:201:mark-read");
    expect(report.afterShortlistMarkReadCancelFocus).toBe("card:201:mark-read");
    expect(report.afterShortlistMarkReadSubmitFocus).toMatch(/^card:(103|202):mark-read$/);
    expect(report.afterHistoryRestoreFocus).toBe("card:301:restore");
    expect(report.historyRestoreUndoStatus).toBe(
      "Book returned to Discover. Undo return to Discover is available.",
    );
  }, 60_000);

  it("supports empty-state and mismatched-results waitlist actions in LibrarrModal with modal close, single toast notice, in-memory shortlist updates, and 320x256 reflow", async () => {
    await browser.loadBundle(bundle);

    const preReflowReport = await browser.evaluate<{
      emptyBannerHasWaitlist: boolean;
      errorAlertText: string;
      emptyBannerStillVisibleAfterError: boolean;
      focusPreservedOnError: boolean;
      modalClosedAfterFirstSubmit: boolean;
      toastNotInertAfterClose: boolean;
      firstSubmitToastText: string;
      firstSubmitToastAnnouncements: string[];
      focusAfterFirstClose: string;
      discoverHas101AfterClose: boolean;
      shortlistHas101: boolean;
      importedCardHasWaitlistButton: boolean;
      savedCardHasWaitlistButton: boolean;
      duplicateClosedModal: boolean;
      duplicateToastText: string;
      mismatchedPromptVisible: boolean;
      waitlistBeforeResultArticles: boolean;
    }>(`(async () => {
      const originalFetch = window.fetch.bind(window);
      window.fetch = async (input, init) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/api/librarr/search/stream')) {
          return new Response('', { status: 404 });
        }
        if (url.includes('/api/librarr/search')) {
          const parsed = new URL(url, window.location.origin);
          const mediaType = parsed.searchParams.get('media_type');
          const results =
            mediaType === 'ebook'
              ? [
                  {
                    id: 'mismatch-1',
                    title: 'Book Alpha (Abridged Study Guide)',
                    author: 'Author 101',
                    format: 'ebook',
                    score: 61,
                  },
                ]
              : [];
          return new Response(JSON.stringify({ results }), {
            status: 200,
            headers: { 'content-type': 'application/json' },
          });
        }
        if (url.includes('/api/telemetry')) {
          return new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } });
        }
        return originalFetch(input, init);
      };

      window.__skipServerSyncOnImport = true;
      window.__mountTriageApp();
      const wait = (ms = 20) => new Promise((r) => setTimeout(r, ms));
      const waitFor = async (predicate, label = 'condition', timeoutMs = 2000) => {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
          if (predicate()) return;
          await wait(10);
        }
        throw new Error('Timed out waiting for ' + label);
      };
      await wait(20);

      const toastLiveRegion = Array.from(
        document.querySelectorAll('#main-content > div > [role="status"], #main-content > div > [role="alert"]'),
      )[2];
      const toastAnnouncements = [];
      let toastMutedBehindModal = false;
      const toastObserver = new MutationObserver(() => {
        const txt = (toastLiveRegion?.textContent || '').trim();
        if (txt) {
          toastAnnouncements.push(txt);
          if (document.querySelector('dialog[open]')) {
            toastMutedBehindModal = true;
          }
        }
      });
      if (toastLiveRegion) {
        toastObserver.observe(toastLiveRegion, { childList: true, characterData: true, subtree: true });
      }

      // 1. Open LibrarrModal from Discover card 101 ('recommended'); configured format is 'audiobook' -> empty results.
      const find101 = document.querySelector('[data-book-card="101"] [data-card-action="librarr"]');
      find101.focus();
      find101.click();
      await waitFor(
        () =>
          Boolean(
            document.querySelector(
              'dialog[open] button[aria-label="Add audiobook to waitlist: Book Alpha by Author 101"]',
            ),
          ),
        'empty-state waitlist button',
      );
      const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
      const emptyWaitlistBtn = dialog.querySelector(
        'button[aria-label="Add audiobook to waitlist: Book Alpha by Author 101"]',
      );
      const emptyBannerHasWaitlist = Boolean(emptyWaitlistBtn) && dialog.textContent.includes('No audiobook results found.');

      // 2. Simulated failure keeps empty-state banner mounted, renders role=alert, and preserves focus on waitlist button.
      emptyWaitlistBtn.focus();
      window.__failNextAction = true;
      emptyWaitlistBtn.click();
      await waitFor(
        () => Boolean(dialog.querySelector('[role="alert"]')) && emptyWaitlistBtn.getAttribute('aria-busy') === 'false',
        'waitlist error alert',
      );
      const errorAlertText = (dialog.querySelector('[role="alert"]')?.textContent || '').trim();
      const emptyBannerStillVisibleAfterError =
        dialog.textContent.includes('No audiobook results found.') && document.contains(emptyWaitlistBtn);
      const focusPreservedOnError = document.activeElement === emptyWaitlistBtn;

      // 3. Submit waitlist for discovered Book 101 ('audiobook') -> closes modal, hands off focus, and announces once on active view.
      toastAnnouncements.length = 0;
      emptyWaitlistBtn.click();
      await waitFor(
        () => !document.querySelector('dialog[open]'),
        'modal close after first waitlist submit',
      );
      await waitFor(
        () => (toastLiveRegion?.textContent || '').trim() === 'Book added to the Librarr wishlist.',
        'waitlist toast after modal close',
      );
      const modalClosedAfterFirstSubmit = !document.querySelector('dialog[open]');
      const mountedToastStack = document.querySelector('[data-sticky-toast-stack]');
      const toastNotInertAfterClose =
        Boolean(mountedToastStack) && !mountedToastStack.hasAttribute('inert') && !toastMutedBehindModal;
      const firstSubmitToastText = (toastLiveRegion?.textContent || '').trim();
      const firstSubmitToastAnnouncements = [...toastAnnouncements];

      const activeEl = document.activeElement;
      const activeCard = activeEl?.closest?.('[data-book-card]')?.getAttribute('data-book-card') || '';
      const activeAction = activeEl?.getAttribute?.('data-card-action') || '';
      const focusAfterFirstClose = activeCard + ':' + activeAction;
      const discoverHas101AfterClose = Boolean(document.querySelector('[data-book-card="101"]'));

      // 4. Switch to Shortlist -> card 101 is imported; repeat audiobook waitlist closes modal and announces duplicate status once.
      const shortlistNav = Array.from(document.querySelectorAll('button')).find((b) =>
        (b.textContent || '').includes('Shortlist'),
      );
      shortlistNav.click();
      await waitFor(() => Boolean(document.querySelector('[data-book-card="101"]')), 'shortlist card 101');
      const card101 = document.querySelector('[data-book-card="101"]');
      const card201 = document.querySelector('[data-book-card="201"]');
      const shortlistHas101 = Boolean(card101);
      ${OPEN_BOOK_DETAILS}
      await openDetails(101);
      const importedCardHasWaitlistButton = Boolean(card101?.querySelector('[data-card-action="import"]'));
      await openDetails(201);
      const savedCardHasWaitlistButton = Boolean(card201?.querySelector('[data-card-action="import"]'));
      document.querySelector('[data-book-details-close]').click();

      const shortlistFind101 = card101.querySelector('[data-card-action="librarr"]');
      shortlistFind101.focus();
      shortlistFind101.click();
      await waitFor(
        () =>
          Boolean(
            document.querySelector(
              'dialog[open] button[aria-label="Add audiobook to waitlist: Book Alpha by Author 101"]',
            ),
          ),
        'reopened empty-state waitlist button',
      );
      toastAnnouncements.length = 0;
      document
        .querySelector('dialog[open] button[aria-label="Add audiobook to waitlist: Book Alpha by Author 101"]')
        .click();
      await waitFor(() => !document.querySelector('dialog[open]'), 'modal close after duplicate waitlist');
      await waitFor(
        () => (toastLiveRegion?.textContent || '').trim() === 'Book is already on the Librarr wishlist for this format.',
        'duplicate waitlist toast after modal close',
      );
      const duplicateClosedModal = !document.querySelector('dialog[open]');
      const duplicateToastText = (toastLiveRegion?.textContent || '').trim();

      // 5. Reopen on Shortlist card 101 and switch format selector to 'ebook' -> mismatched edition results appear alongside 'Add ebook to waitlist'.
      const reopenFind101 = document.querySelector('[data-book-card="101"] [data-card-action="librarr"]');
      reopenFind101.focus();
      reopenFind101.click();
      await waitFor(
        () => Boolean(document.querySelector('dialog[open] #librarr-media-type')),
        'reopened modal for ebook switch',
      );
      const dialog2 = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
      const formatSelect = dialog2.querySelector('#librarr-media-type');
      formatSelect.value = 'ebook';
      formatSelect.dispatchEvent(new Event('change', { bubbles: true }));
      await waitFor(
        () =>
          Boolean(dialog2.querySelector('article')) &&
          Boolean(
            dialog2.querySelector('button[aria-label="Add ebook to waitlist: Book Alpha by Author 101"]'),
          ),
        'mismatched ebook results + waitlist button',
      );
      const ebookWaitlistBtn = dialog2.querySelector(
        'button[aria-label="Add ebook to waitlist: Book Alpha by Author 101"]',
      );
      const firstArticleBtn = dialog2.querySelector('article button');
      const mismatchedPromptVisible = dialog2.textContent.includes('Don’t see the right ebook edition?');
      const waitlistBeforeResultArticles = Boolean(
        ebookWaitlistBtn.compareDocumentPosition(firstArticleBtn) & Node.DOCUMENT_POSITION_FOLLOWING,
      );

      toastObserver.disconnect();
      return {
        emptyBannerHasWaitlist,
        errorAlertText,
        emptyBannerStillVisibleAfterError,
        focusPreservedOnError,
        modalClosedAfterFirstSubmit,
        toastNotInertAfterClose,
        firstSubmitToastText,
        firstSubmitToastAnnouncements,
        focusAfterFirstClose,
        discoverHas101AfterClose,
        shortlistHas101,
        importedCardHasWaitlistButton,
        savedCardHasWaitlistButton,
        duplicateClosedModal,
        duplicateToastText,
        mismatchedPromptVisible,
        waitlistBeforeResultArticles,
      };
    })()`);

    // 6. Verify 320x256 WCAG 1.4.10 reflow inside the open LibrarrModal before submitting second-format waitlist.
    await browser.setViewport(320, 256);
    const reflow320x256 = await browser.evaluate<{
      calloutOverflowPx: number;
      buttonOverflowPx: number;
      buttonMinHeightPx: number;
    }>(`(() => {
      const dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
      const btn = dialog.querySelector('button[aria-label="Add ebook to waitlist: Book Alpha by Author 101"]');
      const callout = btn.closest('form').parentElement;
      return {
        calloutOverflowPx: Math.max(0, callout.scrollWidth - callout.clientWidth),
        buttonOverflowPx: Math.max(0, btn.scrollWidth - btn.clientWidth),
        buttonMinHeightPx: Math.round(btn.getBoundingClientRect().height),
      };
    })()`);
    expect(reflow320x256.calloutOverflowPx).toBeLessThanOrEqual(1);
    expect(reflow320x256.buttonOverflowPx).toBeLessThanOrEqual(1);
    expect(reflow320x256.buttonMinHeightPx).toBeGreaterThanOrEqual(44);

    // 7. Submit second-format waitlist ('ebook') -> closes modal with one fresh wishlist toast notice and zero workspace reloads.
    await browser.setViewport(1280, 900);
    const postSecondFormatReport = await browser.evaluate<{
      modalClosedOnEbookWaitlist: boolean;
      secondFormatToastText: string;
      waitlistCalls: Array<{
        id: number;
        mediaType: string;
        runId: string;
        duplicate: boolean;
      }>;
      refreshAllCount: number;
    }>(`(async () => {
      const wait = (ms = 20) => new Promise((r) => setTimeout(r, ms));
      const waitFor = async (predicate, timeoutMs = 1500) => {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
          if (predicate()) return;
          await wait(10);
        }
        throw new Error('Timed out after ebook waitlist submit');
      };
      const toastLiveRegion = Array.from(
        document.querySelectorAll('#main-content > div > [role="status"], #main-content > div > [role="alert"]'),
      )[2];
      const ebookWaitlistBtn = document.querySelector(
        'dialog[open] button[aria-label="Add ebook to waitlist: Book Alpha by Author 101"]',
      );
      ebookWaitlistBtn.focus();
      ebookWaitlistBtn.click();
      await waitFor(() => !document.querySelector('dialog[open]'));
      await waitFor(
        () => (toastLiveRegion?.textContent || '').trim() === 'Book added to the Librarr wishlist.',
      );
      return {
        modalClosedOnEbookWaitlist: !document.querySelector('dialog[open]'),
        secondFormatToastText: (toastLiveRegion?.textContent || '').trim(),
        waitlistCalls: window.__librarrWaitlistCalls,
        refreshAllCount: window.__refreshAllCount,
      };
    })()`);

    expect(preReflowReport.emptyBannerHasWaitlist).toBe(true);
    expect(preReflowReport.errorAlertText).toContain("Simulated server failure.");
    expect(preReflowReport.emptyBannerStillVisibleAfterError).toBe(true);
    expect(preReflowReport.focusPreservedOnError).toBe(true);
    expect(preReflowReport.modalClosedAfterFirstSubmit).toBe(true);
    expect(preReflowReport.toastNotInertAfterClose).toBe(true);
    expect(preReflowReport.firstSubmitToastText).toBe("Book added to the Librarr wishlist.");
    expect(preReflowReport.firstSubmitToastAnnouncements).toEqual([
      "Book added to the Librarr wishlist.",
    ]);
    expect(preReflowReport.focusAfterFirstClose).toBe("102:librarr");
    expect(preReflowReport.discoverHas101AfterClose).toBe(false);
    expect(preReflowReport.shortlistHas101).toBe(true);
    expect(preReflowReport.importedCardHasWaitlistButton).toBe(false);
    expect(preReflowReport.savedCardHasWaitlistButton).toBe(true);
    expect(preReflowReport.duplicateClosedModal).toBe(true);
    expect(preReflowReport.duplicateToastText).toBe(
      "Book is already on the Librarr wishlist for this format.",
    );
    expect(preReflowReport.mismatchedPromptVisible).toBe(true);
    expect(preReflowReport.waitlistBeforeResultArticles).toBe(true);
    expect(postSecondFormatReport.modalClosedOnEbookWaitlist).toBe(true);
    expect(postSecondFormatReport.secondFormatToastText).toBe("Book added to the Librarr wishlist.");
    expect(postSecondFormatReport.waitlistCalls).toEqual([
      { id: 101, mediaType: "audiobook", runId: "run-triage-1", duplicate: false },
      { id: 101, mediaType: "audiobook", runId: "", duplicate: true },
      { id: 101, mediaType: "ebook", runId: "", duplicate: false },
    ]);
    expect(postSecondFormatReport.refreshAllCount).toBe(0);
  }, 60_000);

  it("exposes Shortlist and Mark Read on passed History cards, preserves focus handoff, and disables Return to Discover across source, null quality, and live genre filter rules", async () => {
    await browser.loadBundle(bundle);

    const report = await browser.evaluate<{
      passed501Actions: string[];
      save501Primary: boolean;
      restore501Tonal: boolean;
      restore501Primary: boolean;
      initialRestorableIds: number[];
      note503: string;
      note504: string;
      note505: string;
      note506: string;
      note507Initial: string;
      afterPassedSaveFocus: string;
      afterPassedSaveUndoFocus: string;
      afterPassedMarkReadCancelFocus: string;
      afterPassedMarkReadSubmitFocus: string;
      restorableIdsAfterUnicodeExclude: number[];
      note507AfterUnicodeExclude: string;
      restorableIdsAfterFilterClear: number[];
      note505AfterFilterClear: string;
      note506AfterFilterClear: string;
      note507AfterFilterClear: string;
    }>(`(async () => {
      window.__mountHistoryRestorationApp();
      const wait = (ms = 20) => new Promise((r) => setTimeout(r, ms));
      const describeFocus = () => {
        const el = document.activeElement;
        if (!el || el === document.body) return 'BODY';
        const card = el.closest('[data-book-card]');
        const cardPart = card ? 'card:' + card.getAttribute('data-book-card') + ':' : '';
        if (el.hasAttribute('data-card-action')) {
          return cardPart + el.getAttribute('data-card-action');
        }
        return el.tagName + ':' + (el.getAttribute('aria-label') || '');
      };
      const waitFor = async (predicate, label = 'condition', timeoutMs = 1500) => {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
          if (predicate()) return;
          await wait(10);
        }
        throw new Error('Timed out waiting for ' + label + ' (focus=' + describeFocus() + ')');
      };
      await wait(25);

      const cardNote = (id) => {
        const card = document.querySelector('[data-book-card="' + id + '"]');
        const restore = card?.querySelector('[data-card-action="restore"]');
        return restore?.disabled ? restore.title : '';
      };
      const enabledRestoreIds = () =>
        Array.from(document.querySelectorAll('[data-book-card]'))
          .filter((card) => {
            const btn = card.querySelector('[data-card-action="restore"]');
            return Boolean(btn && !btn.disabled);
          })
          .map((card) => Number(card.getAttribute('data-book-card')));

      const card501 = document.querySelector('[data-book-card="501"]');
      const passed501Actions = Array.from(card501.querySelectorAll('[data-card-action]')).map(
        (el) => el.getAttribute('data-card-action'),
      );
      const save501 = card501.querySelector('[data-card-action="save"]');
      const restore501 = card501.querySelector('[data-card-action="restore"]');
      const save501Primary = save501.classList.contains('preset-filled-primary-500');
      const restore501Tonal = restore501.classList.contains('preset-tonal-surface');
      const restore501Primary = restore501.classList.contains('preset-filled-primary-500');

      const initialRestorableIds = enabledRestoreIds();
      const note503 = cardNote(503);
      const note504 = cardNote(504);
      const note505 = cardNote(505);
      const note506 = cardNote(506);
      const note507Initial = cardNote(507);

      // Direct Shortlist on passed card 501 -> focus hands off to Shortlist on passed card 502
      save501.focus();
      save501.click();
      await waitFor(() => !document.querySelector('[data-book-card="501"]'), 'passed save removal');
      await wait(15);
      const afterPassedSaveFocus = describeFocus();

      // Undo returns passed card 501 to History and focuses its primary Shortlist button
      const undoSaveBtn = document.querySelector('[data-undo-button]');
      undoSaveBtn.focus();
      undoSaveBtn.click();
      await waitFor(() => Boolean(document.querySelector('[data-book-card="501"]')), 'passed save undo');
      await wait(15);
      const afterPassedSaveUndoFocus = describeFocus();

      // Direct Mark Read on passed card 501 -> cancel restores mark-read button; submit hands off to mark-read on 502
      const markRead501 = document.querySelector('[data-book-card="501"] [data-card-action="mark-read"]');
      markRead501.focus();
      markRead501.click();
      await waitFor(() => Boolean(document.querySelector('dialog [data-modal-initial-focus]')), 'mark read modal');
      document.querySelector('dialog [data-modal-initial-focus]').click();
      await waitFor(() => !document.querySelector('dialog'), 'mark read cancel');
      const afterPassedMarkReadCancelFocus = describeFocus();

      document.activeElement.click();
      await waitFor(() => Boolean(document.querySelector('dialog form button[type="submit"]')), 'mark read reopen');
      const markReadSubmit = document.querySelector('dialog form button[type="submit"]');
      markReadSubmit.focus();
      markReadSubmit.click();
      await waitFor(() => !document.querySelector('dialog') && !document.querySelector('[data-book-card="501"]'), 'mark read submit');
      await wait(15);
      const afterPassedMarkReadSubmitFocus = describeFocus();

      // Live edit #1: add Unicode casefold exclusion ("STRASSE" blocks "Historische Straße") via candidateEligibility delta
      const sourcesNav = Array.from(document.querySelectorAll('header nav button')).find(
        (btn) => (btn.textContent || '').includes('Sources'),
      );
      const historyNav = Array.from(document.querySelectorAll('header nav button')).find(
        (btn) => (btn.textContent || '').includes('History'),
      );
      sourcesNav.click();
      await waitFor(() => Boolean(document.querySelector('form[action*="?/configureSourceFilters"]')), 'sources filter form');
      let filterForm = document.querySelector('form[action*="?/configureSourceFilters"]');
      let includeInput = filterForm.querySelector('input[name="includeGenres"]');
      let excludeInput = filterForm.querySelector('input[name="excludeGenres"]');
      includeInput.value = 'Science Fiction, Strasse';
      includeInput.dispatchEvent(new Event('input', { bubbles: true }));
      excludeInput.value = 'Horror, STRASSE';
      excludeInput.dispatchEvent(new Event('input', { bubbles: true }));
      filterForm.querySelector('button[type="submit"]').click();
      await wait(40);

      historyNav.click();
      await waitFor(() => Boolean(document.querySelector('[data-book-card="507"]')), 'history return after unicode exclude');
      const restorableIdsAfterUnicodeExclude = enabledRestoreIds();
      const note507AfterUnicodeExclude = cardNote(507);

      // Live edit #2: clear genre filters via applyActionDelta (without workspace reload), then return to History
      sourcesNav.click();
      await waitFor(() => Boolean(document.querySelector('form[action*="?/configureSourceFilters"]')), 'sources filter form reopen');
      filterForm = document.querySelector('form[action*="?/configureSourceFilters"]');
      includeInput = filterForm.querySelector('input[name="includeGenres"]');
      excludeInput = filterForm.querySelector('input[name="excludeGenres"]');
      includeInput.value = '';
      includeInput.dispatchEvent(new Event('input', { bubbles: true }));
      excludeInput.value = '';
      excludeInput.dispatchEvent(new Event('input', { bubbles: true }));
      filterForm.querySelector('button[type="submit"]').click();
      await wait(40);

      historyNav.click();
      await waitFor(() => Boolean(document.querySelector('[data-book-card="505"]')), 'history return after clear');
      const restorableIdsAfterFilterClear = enabledRestoreIds();
      const note505AfterFilterClear = cardNote(505);
      const note506AfterFilterClear = cardNote(506);
      const note507AfterFilterClear = cardNote(507);

      return {
        passed501Actions,
        save501Primary,
        restore501Tonal,
        restore501Primary,
        initialRestorableIds,
        note503,
        note504,
        note505,
        note506,
        note507Initial,
        afterPassedSaveFocus,
        afterPassedSaveUndoFocus,
        afterPassedMarkReadCancelFocus,
        afterPassedMarkReadSubmitFocus,
        restorableIdsAfterUnicodeExclude,
        note507AfterUnicodeExclude,
        restorableIdsAfterFilterClear,
        note505AfterFilterClear,
        note506AfterFilterClear,
        note507AfterFilterClear,
      };
    })()`);

    expect(report.passed501Actions).toEqual(["details", "save", "mark-read", "restore"]);
    expect(report.save501Primary).toBe(true);
    expect(report.restore501Tonal).toBe(true);
    expect(report.restore501Primary).toBe(false);
    expect(report.initialRestorableIds).toEqual([501, 502, 507]);
    expect(report.note503).toBe(
      "Re-enable this book’s source in Sources to return it to Discover. You can still shortlist it—and remove it later—or mark it read.",
    );
    expect(report.note504).toBe(
      "This book has not passed Discover catalog quality checks, so it stays off Discover. You can still shortlist it—and remove it later—or mark it read.",
    );
    expect(report.note505).toBe(
      "Update this book’s source genre filters in Sources to return it to Discover. You can still shortlist it—and remove it later—or mark it read.",
    );
    expect(report.note506).toBe(
      "Update this book’s source genre filters in Sources to return it to Discover. You can still shortlist it—and remove it later—or mark it read.",
    );
    expect(report.note507Initial).toBe("");
    expect(report.afterPassedSaveFocus).toBe("card:502:save");
    expect(report.afterPassedSaveUndoFocus).toBe("card:501:save");
    expect(report.afterPassedMarkReadCancelFocus).toBe("card:501:mark-read");
    expect(report.afterPassedMarkReadSubmitFocus).toBe("card:502:mark-read");
    expect(report.restorableIdsAfterUnicodeExclude).toEqual([502]);
    expect(report.note507AfterUnicodeExclude).toBe(
      "Update this book’s source genre filters in Sources to return it to Discover. You can still shortlist it—and remove it later—or mark it read.",
    );
    expect(report.restorableIdsAfterFilterClear).toEqual([502, 505, 506, 507]);
    expect(report.note505AfterFilterClear).toBe("");
    expect(report.note506AfterFilterClear).toBe("");
    expect(report.note507AfterFilterClear).toBe("");
  }, 60_000);

  it("closes MarkReadModal and LibrarrModal before mutating #main-content live regions, keys repeated notices, and persists backup/view StatusRegions", async () => {
    await browser.loadBundle(bundle);

    const report = await browser.evaluate<{
      markReadDialogOpenDuringNotice: number[];
      markReadNoticeText: string;
      librarrSingleDialogOpenDuringNotice: number[];
      librarrSingleNoticeText: string;
      librarrBulkDialogOpenDuringNotice: number[];
      librarrBulkNoticeText: string;
      repeatedPoliteMutations: string[];
      repeatedAlertMutations: string[];
      alertRoleStayedStatic: boolean;
      politeRoleStayedStatic: boolean;
      backupLoadingAnnouncement: string;
      backupErrorAlertAnnouncement: string;
      backupLoadingClearedAfterResolve: string;
      backupNodesPreserved: boolean;
      backupVisibleAndLiveAlertTexts: string[];
      fencedDuplicateSuppressed: string;
      viewSwitchNodesPreserved: boolean;
      shortlistLoadingAnnouncement: string;
      shortlistResolvedAnnouncement: string;
      decisionsLoadingAnnouncement: string;
      decisionsResolvedAnnouncement: string;
      hydratedReturnSilent: string;
    }>(`(async () => {
      const wait = (ms = 20) => new Promise((r) => setTimeout(r, ms));
      const waitFor = async (predicate, label = 'condition', timeoutMs = 2000) => {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
          if (predicate()) return;
          await wait(10);
        }
        throw new Error('Timed out waiting for ' + label);
      };

      let librarrSearchResults = [
        { id: 'lib-1', title: 'Book Alpha Hardcover', author: 'Author 101', score: 96, format: 'audiobook' },
      ];
      let holdBackups = false;
      let holdBackupsResolver = null;
      let holdOverview = false;
      let holdOverviewResolver = null;
      const originalFetch = window.fetch;
      window.fetch = async (input, init) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/api/librarr/search/stream')) {
          return new Response('Not supported', { status: 404 });
        }
        if (url.includes('/api/librarr/search')) {
          return new Response(JSON.stringify({ results: librarrSearchResults }), {
            status: 200,
            headers: { 'content-type': 'application/json' },
          });
        }
        if (url.includes('/api/librarr/download')) {
          return new Response(
            JSON.stringify({ candidate: { id: 101, status: 'imported' } }),
            { status: 200, headers: { 'content-type': 'application/json' } },
          );
        }
        if (url.includes('/api/backups')) {
          if (holdBackups) {
            const payload = await new Promise((resolve) => {
              holdBackupsResolver = resolve;
            });
            return new Response(JSON.stringify(payload), {
              status: 200,
              headers: { 'content-type': 'application/json' },
            });
          }
          return new Response(
            JSON.stringify({
              enabled: true,
              interval_hours: 24,
              retention_count: 7,
              retention_enabled: true,
              evidence_rotation_enabled: false,
              evidence_used_bytes: 0,
              evidence_quota_bytes: 1024,
              evidence_status: 'ok',
              database_size_bytes: 4096,
              backup_total_size_bytes: 0,
              last_success_at: null,
              last_error: null,
              recovery_hold: false,
              recovery_hold_at: null,
              backups: [],
            }),
            { status: 200, headers: { 'content-type': 'application/json' } },
          );
        }
        if (url.includes('/api/overview')) {
          if (holdOverview) {
            const payload = await new Promise((resolve) => {
              holdOverviewResolver = resolve;
            });
            return new Response(JSON.stringify(payload), {
              status: 200,
              headers: { 'content-type': 'application/json' },
            });
          }
          return new Response(JSON.stringify({ history: [], hydrated: { history: true } }), {
            status: 200,
            headers: { 'content-type': 'application/json' },
          });
        }
        if (url.includes('/api/candidates/quality') || url.includes('/api/llm/models')) {
          return new Response(JSON.stringify({ providers: [], audit: { active: false } }), {
            status: 200,
            headers: { 'content-type': 'application/json' },
          });
        }
        if (url.includes('/api/jobs') || url.includes('/api/telemetry')) {
          return new Response(JSON.stringify({ jobs: [] }), {
            status: 200,
            headers: { 'content-type': 'application/json' },
          });
        }
        return originalFetch ? originalFetch(input, init) : new Response('{}', { status: 200 });
      };

      // 1. MarkReadModal + LibrarrModal (single & bulk) close <dialog> BEFORE mutating #main-content live regions
      window.__mountTriageApp('http://bookward.test/');
      await wait(25);

      const topLiveRegions = Array.from(
        document.querySelectorAll('#main-content > div > [role="status"], #main-content > div > [role="alert"]'),
      );
      const alertNoticeRegion = topLiveRegions[0];
      const politeNoticeRegion = topLiveRegions[2];

      const noticeEvents = [];
      const modalGateObserver = new MutationObserver(() => {
        const text = (politeNoticeRegion.textContent || '').trim();
        if (text) {
          noticeEvents.push({
            text,
            openDialogs: document.querySelectorAll('dialog[open]').length,
          });
        }
      });
      modalGateObserver.observe(politeNoticeRegion, {
        childList: true,
        characterData: true,
        subtree: true,
      });

      // 1a. MarkReadModal submit
      const menuTrigger101 = document.querySelector('button[aria-controls="read-menu-panel-101"]');
      menuTrigger101.click();
      await waitFor(() => Boolean(document.querySelector('#read-menu-panel-101:not([hidden]) button')), 'read menu 101');
      document.querySelector('#read-menu-panel-101:not([hidden]) button').click();
      await waitFor(() => Boolean(document.querySelector('dialog[open] form button[type="submit"]')), 'markRead dialog');
      noticeEvents.length = 0;
      document.querySelector('dialog[open] form button[type="submit"]').click();
      await waitFor(
        () => noticeEvents.some((e) => e.text === 'Marked as read.'),
        'Marked as read notice',
      );
      const markReadDialogOpenDuringNotice = noticeEvents.map((e) => e.openDialogs);
      const markReadNoticeText = politeNoticeRegion.textContent || '';

      // 1b. LibrarrModal single-item Add
      const librarrBtn102 = document.querySelector('[data-book-card="102"] [data-card-action="librarr"]');
      librarrBtn102.click();
      await waitFor(
        () =>
          Boolean(document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]')) &&
          Array.from(document.querySelectorAll('dialog[open] button')).some((b) => (b.textContent || '').trim() === 'Add'),
        'Librarr single search results',
      );
      noticeEvents.length = 0;
      const singleAddBtn = Array.from(document.querySelectorAll('dialog[open] button')).find(
        (b) => (b.textContent || '').trim() === 'Add',
      );
      singleAddBtn.click();
      await waitFor(
        () => noticeEvents.some((e) => e.text === 'Book Alpha Hardcover added to Librarr.'),
        'Librarr single add notice',
      );
      const librarrSingleDialogOpenDuringNotice = noticeEvents.map((e) => e.openDialogs);
      const librarrSingleNoticeText = politeNoticeRegion.textContent || '';

      // 1c. LibrarrModal bulk high-confidence Add
      librarrSearchResults = [
        { id: 'lib-2a', title: 'Book Gamma Part 1', author: 'Author 103', score: 95, format: 'audiobook' },
        { id: 'lib-2b', title: 'Book Gamma Part 2', author: 'Author 103', score: 92, format: 'audiobook' },
      ];
      const librarrBtn103 = document.querySelector('[data-book-card="103"] [data-card-action="librarr"]');
      librarrBtn103.click();
      await waitFor(
        () =>
          Array.from(document.querySelectorAll('dialog[open] button')).some((b) =>
            (b.textContent || '').includes('Add high-confidence matches'),
          ),
        'Librarr bulk button',
      );
      noticeEvents.length = 0;
      const bulkAddBtn = Array.from(document.querySelectorAll('dialog[open] button')).find((b) =>
        (b.textContent || '').includes('Add high-confidence matches'),
      );
      bulkAddBtn.click();
      await waitFor(
        () => noticeEvents.some((e) => e.text === '2 high-confidence matches added to Librarr.'),
        'Librarr bulk add notice',
      );
      const librarrBulkDialogOpenDuringNotice = noticeEvents.map((e) => e.openDialogs);
      const librarrBulkNoticeText = politeNoticeRegion.textContent || '';
      modalGateObserver.disconnect();

      // 2. Repeated identical polite notices (<5000ms) and error alerts (<6500ms) clear to "" and restore
      let alertRoleStayedStatic = true;
      let politeRoleStayedStatic = true;
      const checkStaticRoles = () => {
        if (
          alertNoticeRegion.getAttribute('role') !== 'alert' ||
          alertNoticeRegion.getAttribute('aria-live') !== 'assertive'
        ) {
          alertRoleStayedStatic = false;
        }
        if (
          politeNoticeRegion.getAttribute('role') !== 'status' ||
          politeNoticeRegion.getAttribute('aria-live') !== 'polite'
        ) {
          politeRoleStayedStatic = false;
        }
      };

      window.__setPageForm({ message: 'Source preference updated.' });
      await waitFor(() => politeNoticeRegion.textContent === 'Source preference updated.', 'first polite notice');
      checkStaticRoles();

      const repeatedPoliteMutations = [];
      const politeRepeatObserver = new MutationObserver(() => {
        checkStaticRoles();
        repeatedPoliteMutations.push(politeNoticeRegion.textContent ?? '');
      });
      politeRepeatObserver.observe(politeNoticeRegion, {
        childList: true,
        characterData: true,
        subtree: true,
      });
      window.__setPageForm({ message: 'Source preference updated.' });
      await waitFor(() => repeatedPoliteMutations.length >= 2, 'repeated polite notice');
      politeRepeatObserver.disconnect();

      window.__setPageForm({ message: 'Enter a valid date.', error: true });
      await waitFor(() => alertNoticeRegion.textContent === 'Enter a valid date.', 'first error alert');
      checkStaticRoles();

      const repeatedAlertMutations = [];
      const alertRepeatObserver = new MutationObserver(() => {
        checkStaticRoles();
        repeatedAlertMutations.push(alertNoticeRegion.textContent ?? '');
      });
      alertRepeatObserver.observe(alertNoticeRegion, {
        childList: true,
        characterData: true,
        subtree: true,
      });
      window.__setPageForm({ message: 'Enter a valid date.', error: true });
      await waitFor(() => repeatedAlertMutations.length >= 2, 'repeated error alert');
      alertRepeatObserver.disconnect();

      // 3. Settings #backup-recovery persistent StatusRegions during loading, last_error, and restoreFence
      holdBackups = true;
      holdBackupsResolver = null;
      window.__mountTriageApp('http://bookward.test/', {
        backupStatus: null,
        restoreFenced: false,
        restoreFenceDetail: '',
      });
      await wait(20);
      const settingsNav = Array.from(document.querySelectorAll('header nav button')).find((b) =>
        (b.textContent || '').includes('Settings'),
      );
      settingsNav.click();
      await waitFor(
        () => Boolean(document.querySelector('#backup-recovery')) && Boolean(holdBackupsResolver),
        'Settings #backup-recovery mount and /api/backups fetch',
      );
      const backupPoliteBefore = document.querySelector('#backup-recovery [role="status"]');
      const backupAlertBefore = document.querySelector('#backup-recovery [role="alert"]');
      await waitFor(
        () => (backupPoliteBefore?.textContent || '').trim() === 'Loading backup status…',
        'backup loading status announcement',
      );
      const backupLoadingAnnouncement = (backupPoliteBefore?.textContent || '').trim();

      holdBackups = false;
      holdBackupsResolver({
        enabled: true,
        interval_hours: 24,
        retention_count: 7,
        retention_enabled: true,
        evidence_rotation_enabled: false,
        evidence_used_bytes: 0,
        evidence_quota_bytes: 1024,
        evidence_status: 'ok',
        database_size_bytes: 4096,
        backup_total_size_bytes: 0,
        last_success_at: null,
        last_error: 'Backup snapshot failed: disk full.',
        recovery_hold: false,
        recovery_hold_at: null,
        backups: [],
      });
      holdBackupsResolver = null;
      await waitFor(
        () => (backupAlertBefore?.textContent || '').trim() === 'Backup snapshot failed: disk full.',
        'backup last_error alert announcement (section=' + (document.querySelector('#backup-recovery')?.textContent || '').slice(0, 120) + ')',
      );
      const backupPoliteAfter = document.querySelector('#backup-recovery [role="status"]');
      const backupAlertAfter = document.querySelector('#backup-recovery [role="alert"]');
      const backupNodesPreserved =
        backupPoliteBefore === backupPoliteAfter && backupAlertBefore === backupAlertAfter;
      const backupErrorAlertAnnouncement = (backupAlertAfter?.textContent || '').trim();
      const backupLoadingClearedAfterResolve = (backupPoliteAfter?.textContent || '').trim();
      const backupVisibleAndLiveAlertTexts = Array.from(
        document.querySelectorAll('#backup-recovery [role="alert"]'),
      )
        .map((el) => (el.textContent || '').trim())
        .filter(Boolean);

      // Verify no duplicate alert when restoreFenced already renders restoreFenceDetail in role="alert"
      window.__mountTriageApp('http://bookward.test/?view=settings', {
        backupStatus: {
          enabled: true,
          interval_hours: 24,
          retention_count: 7,
          retention_enabled: true,
          evidence_rotation_enabled: false,
          evidence_used_bytes: 0,
          evidence_quota_bytes: 1024,
          evidence_status: 'ok',
          database_size_bytes: 4096,
          backup_total_size_bytes: 0,
          last_success_at: null,
          last_error: 'Interrupted restore journal detected.',
          recovery_hold: false,
          recovery_hold_at: null,
          backups: [],
        },
        restoreFenced: true,
        restoreFenceDetail: 'Interrupted restore journal detected.',
      });
      await waitFor(() => Boolean(document.querySelector('#backup-recovery')), 'fenced #backup-recovery');
      await wait(30);
      const fencedSrAlert = document.querySelector('#backup-recovery [role="alert"].sr-only');
      const fencedDuplicateSuppressed = (fencedSrAlert?.textContent || '').trim();

      // 4. Hoisted shell recommendation & reading-history StatusRegions stay mounted across view switches
      window.__mountTriageApp('http://bookward.test/', {
        books: [
          { id: 101, title: 'Book Alpha', author: 'Author 101', status: 'recommended', score: 94, genres: ['Sci-Fi'], synopsis: 'S', reason: 'R', cover_url: '', recommendation_run_id: 'run-triage-1' },
        ],
        decisions: [],
        shortlistCount: 2,
        hydrated: { discover: true, saved: false, decisions: false, history: false },
        restoreFenced: false,
        restoreFenceDetail: '',
      });
      await wait(25);
      const shellRegionsOnDiscover = Array.from(
        document.querySelectorAll('#main-content > div > [role="status"]'),
      );
      const shellRecRegion = shellRegionsOnDiscover[2];
      const shellReadHistoryRegion = shellRegionsOnDiscover[3];

      // Switch to unhydrated Shortlist -> announces Loading your shortlist…, then resolves
      holdOverview = true;
      holdOverviewResolver = null;
      const shortlistNav = Array.from(document.querySelectorAll('header nav button')).find((b) =>
        (b.textContent || '').includes('Shortlist'),
      );
      shortlistNav.click();
      await waitFor(
        () =>
          (shellRecRegion?.textContent || '').trim() === 'Loading your shortlist…' &&
          Boolean(holdOverviewResolver),
        'shortlist hydration loading announcement',
      );
      const shortlistLoadingAnnouncement = (shellRecRegion?.textContent || '').trim();
      holdOverview = false;
      holdOverviewResolver({
        books: [
          { id: 201, title: 'Saved Delta', author: 'Author 201', status: 'saved', score: 92, genres: ['Sci-Fi'], synopsis: 'S', reason: 'R', cover_url: '' },
          { id: 202, title: 'Saved Epsilon', author: 'Author 202', status: 'saved', score: 91, genres: ['Sci-Fi'], synopsis: 'S', reason: 'R', cover_url: '' },
        ],
        shortlistCount: 2,
      });
      holdOverviewResolver = null;
      await waitFor(
        () => (shellRecRegion?.textContent || '').trim() === 'Showing 2 shortlist books.',
        'shortlist hydrated announcement',
      );
      const shortlistResolvedAnnouncement = (shellRecRegion?.textContent || '').trim();

      // Switch to unhydrated History (decisions) -> announces Loading past decisions…, then resolves
      holdOverview = true;
      holdOverviewResolver = null;
      const historyNav = Array.from(document.querySelectorAll('header nav button')).find((b) =>
        (b.textContent || '').includes('History'),
      );
      historyNav.click();
      await waitFor(
        () =>
          (shellRecRegion?.textContent || '').trim() === 'Loading past decisions…' &&
          Boolean(holdOverviewResolver),
        'decisions hydration loading announcement',
      );
      const decisionsLoadingAnnouncement = (shellRecRegion?.textContent || '').trim();
      holdOverview = false;
      holdOverviewResolver({
        decisions: [
          { id: 301, title: 'Deferred Zeta', author: 'Author 301', status: 'maybe_later', score: 88, genres: ['Sci-Fi'], synopsis: 'S', reason: 'R', cover_url: '' },
        ],
        decisions_has_more: false,
        decision_genres: ['Sci-Fi'],
      });
      holdOverviewResolver = null;
      await waitFor(
        () => (shellRecRegion?.textContent || '').trim() === 'Showing 1 past decision.',
        'decisions hydrated announcement',
      );
      const decisionsResolvedAnnouncement = (shellRecRegion?.textContent || '').trim();

      // Return to already-hydrated Discover -> clears silently without re-mounting nodes
      const discoverNav = Array.from(document.querySelectorAll('header nav button')).find((b) =>
        (b.textContent || '').includes('Discover'),
      );
      discoverNav.click();
      await wait(40);
      const shellRegionsAfterRoundtrip = Array.from(
        document.querySelectorAll('#main-content > div > [role="status"]'),
      );
      const viewSwitchNodesPreserved =
        shellRecRegion === shellRegionsAfterRoundtrip[2] &&
        shellReadHistoryRegion === shellRegionsAfterRoundtrip[3];
      const hydratedReturnSilent = (shellRecRegion?.textContent || '').trim();

      window.fetch = originalFetch;
      return {
        markReadDialogOpenDuringNotice,
        markReadNoticeText,
        librarrSingleDialogOpenDuringNotice,
        librarrSingleNoticeText,
        librarrBulkDialogOpenDuringNotice,
        librarrBulkNoticeText,
        repeatedPoliteMutations,
        repeatedAlertMutations,
        alertRoleStayedStatic,
        politeRoleStayedStatic,
        backupLoadingAnnouncement,
        backupErrorAlertAnnouncement,
        backupLoadingClearedAfterResolve,
        backupNodesPreserved,
        backupVisibleAndLiveAlertTexts,
        fencedDuplicateSuppressed,
        viewSwitchNodesPreserved,
        shortlistLoadingAnnouncement,
        shortlistResolvedAnnouncement,
        decisionsLoadingAnnouncement,
        decisionsResolvedAnnouncement,
        hydratedReturnSilent,
      };
    })()`);

    expect(report.markReadDialogOpenDuringNotice).toEqual([0]);
    expect(report.markReadNoticeText).toBe("Marked as read.");
    expect(report.librarrSingleDialogOpenDuringNotice).toEqual([0]);
    expect(report.librarrSingleNoticeText).toBe("Book Alpha Hardcover added to Librarr.");
    expect(report.librarrBulkDialogOpenDuringNotice).toEqual([0]);
    expect(report.librarrBulkNoticeText).toBe("2 high-confidence matches added to Librarr.");
    expect(report.repeatedPoliteMutations).toEqual(["", "Source preference updated."]);
    expect(report.repeatedAlertMutations).toEqual(["", "Enter a valid date."]);
    expect(report.alertRoleStayedStatic).toBe(true);
    expect(report.politeRoleStayedStatic).toBe(true);
    expect(report.backupLoadingAnnouncement).toBe("Loading backup status…");
    expect(report.backupErrorAlertAnnouncement).toBe("Backup snapshot failed: disk full.");
    expect(report.backupLoadingClearedAfterResolve).toBe("");
    expect(report.backupNodesPreserved).toBe(true);
    expect(report.backupVisibleAndLiveAlertTexts).toEqual([
      "Backup snapshot failed: disk full.",
    ]);
    expect(report.fencedDuplicateSuppressed).toBe("");
    expect(report.viewSwitchNodesPreserved).toBe(true);
    expect(report.shortlistLoadingAnnouncement).toBe("Loading your shortlist…");
    expect(report.shortlistResolvedAnnouncement).toBe("Showing 2 shortlist books.");
    expect(report.decisionsLoadingAnnouncement).toBe("Loading past decisions…");
    expect(report.decisionsResolvedAnnouncement).toBe("Showing 1 past decision.");
    expect(report.hydratedReturnSilent).toBe("");
  }, 60_000);

  it("guards detached Librarr attribution, short-query validation announcements, waitlist pending states, and bulk high-confidence retries in Chromium", async () => {
    await browser.loadBundle(bundle);
    await browser.setViewport(1280, 900);

    const guardReport = await browser.evaluate<{
      shortQueryClearedResults: boolean;
      shortQueryAriaInvalid: string | null;
      shortQueryDescribedBy: string | null;
      shortQueryAlertRoleCount: number;
      shortQueryRepeatMutations: string[];
      detachedNoticeVisible: boolean;
      waitlistHiddenWhenDetached: boolean;
      resetRestoredQuery: string;
      waitlistVisibleAfterReset: boolean;
      detachedDownloadBody: Record<string, unknown>;
      discoverStillHas101And102: boolean;
      refreshCountAfterDetachedDownload: number;
      bulkDisabledWhileWaitlistPending: boolean;
      addDisabledWhileWaitlistPending: boolean;
      bulkFirstAttemptError: string;
      bulkRetryClosedWithoutError: boolean;
      bulkDownloadPayloadsCount: number;
    }>(`(async () => {
      const downloadPayloads = [];
      let failSecondBulkDownloadOnce = true;
      let releaseWaitlistDispatch = null;
      const originalDispatch = window.__triageServerDispatch;
      window.__triageServerDispatch = async (actionUrl, formData) => {
        const act = decodeURIComponent(actionUrl.search);
        if (act.includes('/importLibrar') && window.__holdNextWaitlist) {
          window.__holdNextWaitlist = false;
          await new Promise((resolve) => {
            releaseWaitlistDispatch = resolve;
          });
          return { type: 'failure', status: 500, data: { message: 'Waitlist held test cancelled', error: true } };
        }
        return originalDispatch(actionUrl, formData);
      };

      const originalFetch = window.fetch.bind(window);
      window.fetch = async (input, init) => {
        const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
        if (url.includes('/api/librarr/search/stream')) {
          return new Response('', { status: 404 });
        }
        if (url.includes('/api/librarr/search')) {
          const parsed = new URL(url, window.location.origin);
          const q = (parsed.searchParams.get('q') || '').trim();
          let results = [];
          if (q.toLowerCase().includes('book beta')) {
            results = [
              { id: 'beta-1', title: 'Book Beta', author: 'Author 102', format: 'audiobook', score: 96 },
            ];
          } else {
            results = [
              { id: 'alpha-1', title: 'Book Alpha (Unabridged)', author: 'Author 101', format: 'audiobook', score: 95 },
              { id: 'alpha-2', title: 'Book Alpha: Collector Edition', author: 'Author 101', format: 'audiobook', score: 92 },
            ];
          }
          return new Response(JSON.stringify({ results }), {
            status: 200,
            headers: { 'content-type': 'application/json' },
          });
        }
        if (url.includes('/api/librarr/download')) {
          const parsedBody = JSON.parse(String(init?.body || '{}'));
          downloadPayloads.push(parsedBody);
          if (parsedBody?.result?.id === 'alpha-2' && failSecondBulkDownloadOnce) {
            failSecondBulkDownloadOnce = false;
            return new Response(JSON.stringify({ message: 'Temporary indexer error' }), {
              status: 502,
              headers: { 'content-type': 'application/json' },
            });
          }
          if (parsedBody.candidate_id) {
            return new Response(
              JSON.stringify({
                ok: true,
                candidate: { id: parsedBody.candidate_id, status: 'imported' },
              }),
              { status: 200, headers: { 'content-type': 'application/json' } },
            );
          }
          return new Response(JSON.stringify({ ok: true }), {
            status: 200,
            headers: { 'content-type': 'application/json' },
          });
        }
        if (url.includes('/api/telemetry')) {
          return new Response('{}', { status: 200, headers: { 'content-type': 'application/json' } });
        }
        return originalFetch(input, init);
      };

      window.__mountTriageApp();
      const wait = (ms = 20) => new Promise((r) => setTimeout(r, ms));
      const waitFor = async (predicate, label = 'condition', timeoutMs = 2000) => {
        const deadline = Date.now() + timeoutMs;
        while (Date.now() < deadline) {
          if (predicate()) return;
          await wait(10);
        }
        throw new Error('Timed out waiting for ' + label);
      };
      await wait(20);

      // 1. Open LibrarrModal on Discover card 101 ('Book Alpha'); initial search populates 2 results.
      const find101 = document.querySelector('[data-book-card="101"] [data-card-action="librarr"]');
      find101.focus();
      find101.click();
      await waitFor(
        () => document.querySelectorAll('dialog[open] article').length === 2,
        'initial 2 results',
      );
      let dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');
      const statusRegion = dialog.querySelector('[role="status"]');
      const statusMutations = [];
      const statusObserver = new MutationObserver(() => {
        statusMutations.push(statusRegion.textContent ?? '');
      });
      statusObserver.observe(statusRegion, { childList: true, characterData: true, subtree: true });

      // 2. Enter < 2 characters ('x') and submit twice -> clears results, marks input aria-invalid="true", and re-announces on repeat submit.
      const queryInput = dialog.querySelector('#librarr-search-query');
      queryInput.value = 'x';
      queryInput.dispatchEvent(new Event('input', { bubbles: true }));
      statusMutations.length = 0;
      const searchForm = queryInput.closest('form');
      searchForm.requestSubmit();
      await waitFor(
        () => statusMutations.includes('Enter at least two characters.'),
        'first short-query StatusRegion announcement',
      );
      const shortQueryClearedResults = dialog.querySelectorAll('article').length === 0;
      const shortQueryAriaInvalid = queryInput.getAttribute('aria-invalid');
      const shortQueryDescribedBy = queryInput.getAttribute('aria-describedby');
      const shortQueryAlertRoleCount = dialog.querySelectorAll('[role="alert"]').length;

      statusMutations.length = 0;
      searchForm.requestSubmit();
      await waitFor(
        () =>
          statusMutations.includes('') &&
          statusMutations.at(-1) === 'Enter at least two characters.',
        'repeat short-query StatusRegion announcement',
      );
      const shortQueryRepeatMutations = [...statusMutations];

      // 3. Edit query to another Discover card ('Book Beta') -> shows detached notice + reset button, hides waitlist prompt.
      queryInput.value = 'Book Beta';
      queryInput.dispatchEvent(new Event('input', { bubbles: true }));
      searchForm.requestSubmit();
      await waitFor(
        () =>
          dialog.querySelectorAll('article').length === 1 &&
          Boolean(dialog.querySelector('[data-librarr-detached-notice]')),
        'detached search results and notice',
      );
      const detachedNoticeVisible = Boolean(dialog.querySelector('[data-librarr-detached-notice]'));
      const waitlistHiddenWhenDetached = !dialog.querySelector('form[action*="?/importLibrar"]');

      // Click Reset search -> restores original book query ('Book Alpha Author 101') and re-enables waitlist prompt.
      dialog.querySelector('[data-librarr-reset-query]').click();
      await waitFor(
        () =>
          dialog.querySelectorAll('article').length === 2 &&
          !dialog.querySelector('[data-librarr-detached-notice]'),
        'reset back to attached book query',
      );
      const resetRestoredQuery = queryInput.value;
      const waitlistVisibleAfterReset = Boolean(dialog.querySelector('form[action*="?/importLibrar"]'));

      // 4. Search 'Book Beta' again and download -> omits candidate_id & run_id and leaves BOTH card 101 and card 102 unchanged on Discover!
      queryInput.value = 'Book Beta';
      queryInput.dispatchEvent(new Event('input', { bubbles: true }));
      searchForm.requestSubmit();
      await waitFor(
        () =>
          dialog.querySelectorAll('article').length === 1 &&
          Boolean(dialog.querySelector('button[aria-label="Add Book Beta to Librarr"]')),
        'detached Book Beta result button',
      );
      statusObserver.disconnect();
      dialog.querySelector('button[aria-label="Add Book Beta to Librarr"]').click();
      await waitFor(() => !document.querySelector('dialog[open]'), 'modal close after detached download');
      await wait(20);
      const detachedDownloadBody = downloadPayloads[0] || {};
      const discoverStillHas101And102 =
        Boolean(document.querySelector('[data-book-card="101"]')) &&
        Boolean(document.querySelector('[data-book-card="102"]'));
      const refreshCountAfterDetachedDownload = window.__refreshAllCount;

      // 5. Reopen on card 101 -> verify waitlist pending disables bulk & per-result Add buttons, then test bulk retry accounting!
      document.querySelector('[data-book-card="101"] [data-card-action="librarr"]').click();
      await waitFor(
        () => document.querySelectorAll('dialog[open] article').length === 2,
        'reopened modal with 2 high-confidence matches',
      );
      dialog = document.querySelector('dialog[open][aria-labelledby="librarr-search-title"]');

      window.__holdNextWaitlist = true;
      const waitlistBtn = dialog.querySelector(
        'button[aria-label="Add audiobook to waitlist: Book Alpha by Author 101"]',
      );
      waitlistBtn.click();
      await waitFor(
        () => waitlistBtn.getAttribute('aria-busy') === 'true',
        'waitlist in-flight pending state',
      );
      const getBulkButton = () => Array.from(dialog.querySelectorAll('button')).find((b) =>
        (b.textContent || '').includes('Add high-confidence matches'),
      );
      let bulkBtn = getBulkButton();
      const firstAddBtn = dialog.querySelector('article button');
      const bulkDisabledWhileWaitlistPending = bulkBtn?.getAttribute('aria-disabled') === 'true';
      const addDisabledWhileWaitlistPending = firstAddBtn?.getAttribute('aria-disabled') === 'true';
      releaseWaitlistDispatch?.();
      await waitFor(
        () => waitlistBtn.getAttribute('aria-busy') === 'false',
        'waitlist hold released',
      );

      // 6. Bulk high-confidence attempt 1: alpha-1 succeeds, alpha-2 fails -> 1 match could not be added.
      downloadPayloads.length = 0;
      bulkBtn.click();
      await waitFor(
        () =>
          Boolean(dialog.querySelector('#librarr-search-error')) &&
          getBulkButton()?.getAttribute('aria-busy') === 'false',
        'bulk partial failure alert',
      );
      bulkBtn = getBulkButton();
      const bulkFirstAttemptError = (dialog.querySelector('#librarr-search-error')?.textContent || '').trim();

      // Bulk retry attempt 2: alpha-1 returns 'already_added' (no duplicate POST), alpha-2 succeeds -> closes modal without error!
      bulkBtn.click();
      await waitFor(() => !document.querySelector('dialog[open]'), 'modal close on bulk retry completion');
      await wait(20);
      const bulkRetryClosedWithoutError = !document.querySelector('dialog[open]');
      const bulkDownloadPayloadsCount = downloadPayloads.length;

      return {
        shortQueryClearedResults,
        shortQueryAriaInvalid,
        shortQueryDescribedBy,
        shortQueryAlertRoleCount,
        shortQueryRepeatMutations,
        detachedNoticeVisible,
        waitlistHiddenWhenDetached,
        resetRestoredQuery,
        waitlistVisibleAfterReset,
        detachedDownloadBody,
        discoverStillHas101And102,
        refreshCountAfterDetachedDownload,
        bulkDisabledWhileWaitlistPending,
        addDisabledWhileWaitlistPending,
        bulkFirstAttemptError,
        bulkRetryClosedWithoutError,
        bulkDownloadPayloadsCount,
      };
    })()`);

    expect(guardReport.shortQueryClearedResults).toBe(true);
    expect(guardReport.shortQueryAriaInvalid).toBe("true");
    expect(guardReport.shortQueryDescribedBy).toBe(
      "librarr-search-query-error librarr-search-query-hint",
    );
    expect(guardReport.shortQueryAlertRoleCount).toBe(0);
    expect(guardReport.shortQueryRepeatMutations).toContain("Enter at least two characters.");
    expect(guardReport.detachedNoticeVisible).toBe(true);
    expect(guardReport.waitlistHiddenWhenDetached).toBe(true);
    expect(guardReport.resetRestoredQuery).toBe("Book Alpha Author 101");
    expect(guardReport.waitlistVisibleAfterReset).toBe(true);
    expect(guardReport.detachedDownloadBody).toEqual({
      media_type: "audiobook",
      result: {
        id: "beta-1",
        title: "Book Beta",
        author: "Author 102",
        format: "audiobook",
        score: 96,
      },
    });
    expect("candidate_id" in guardReport.detachedDownloadBody).toBe(false);
    expect("run_id" in guardReport.detachedDownloadBody).toBe(false);
    expect(guardReport.discoverStillHas101And102).toBe(true);
    expect(guardReport.refreshCountAfterDetachedDownload).toBe(0);
    expect(guardReport.bulkDisabledWhileWaitlistPending).toBe(true);
    expect(guardReport.addDisabledWhileWaitlistPending).toBe(true);
    expect(guardReport.bulkFirstAttemptError).toContain("1 match could not be added.");
    expect(guardReport.bulkRetryClosedWithoutError).toBe(true);
    // Attempt 1 sent alpha-1 + alpha-2 (2 requests); Attempt 2 skipped alpha-1 and sent only alpha-2 (1 request) -> 3 total
    expect(guardReport.bulkDownloadPayloadsCount).toBe(3);
  }, 60_000);
});
