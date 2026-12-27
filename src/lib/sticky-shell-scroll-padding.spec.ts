import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, it, vi } from "vitest";
import { parse } from "svelte/compiler";
import {
  MAIN_SCROLL_PADDING_BOTTOM_VAR,
  MAIN_SCROLL_PADDING_TOP_VAR,
  MIN_CLEAR_VIEWPORT_HEIGHT_PX,
  ROOT_SCROLL_PADDING_BOTTOM_VAR,
  ROOT_SCROLL_PADDING_TOP_VAR,
  SHELL_HEADER_BOTTOM_VAR,
  SHELL_NAV_TOP_VAR,
  SHELL_TOAST_BOTTOM_VAR,
  computeInnerScrollportPadding,
  computeStickyShellMetrics,
  observeStickyElements,
  resetStickyShellScrollTop,
  scrollIntoStickyShellView,
  stickyShell,
  stickyShellToast,
  subscribeStickyShell,
} from "./sticky-shell";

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

describe("sticky shell scroll padding (WCAG 2.2 C43)", () => {
  it("scopes data-sticky-shell to the reader shell and avoids double Librarr scroll offsets", () => {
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

    const toastStacks = elements.filter((el) => el.attributes.has("data-sticky-toast-stack"));
    expect(toastStacks).toHaveLength(1);
    expect(toastStacks[0].start).toBeGreaterThanOrEqual(shell.start);
    expect(toastStacks[0].end).toBeLessThanOrEqual(shell.end);

    // Single owner check: neither +page.svelte nor ThemePicker.svelte spins up competing header/nav/toast ResizeObservers.
    expect(readerSource).not.toContain("syncScrollPadding");
    expect(readerSource).not.toContain("data-shell-reflow");
    const themePickerSource = readRelative("./components/ThemePicker.svelte");
    expect(themePickerSource).toContain("subscribeStickyShell");
    expect(themePickerSource).not.toContain("new ResizeObserver");
    expect(themePickerSource).not.toContain("observeStickyElements");

    for (const page of standalonePages) {
      const standaloneElements = collectElements(
        parse(readRelative(page), { modern: true }).fragment,
      );
      const leaked = standaloneElements.filter((el) => el.attributes.has("data-sticky-shell"));
      expect(leaked, `${page} should not set data-sticky-shell`).toEqual([]);
    }
  });

  it("defines scoped root scroll-padding fallbacks, toast offset, switch scroll-margin-block, and demotion rules in layout.css", () => {
    const css = readRelative("../routes/layout.css");

    expect(css).toMatch(
      /html:has\(\[data-sticky-shell\]\)\s*\{[^}]*scroll-padding-top:\s*var\(\s*--sticky-shell-scroll-padding-top,\s*calc\(5rem\s*\+\s*env\(safe-area-inset-top,\s*0px\)\)\s*\);[^}]*scroll-padding-bottom:\s*var\(\s*--sticky-shell-scroll-padding-bottom,\s*calc\(5rem\s*\+\s*env\(safe-area-inset-bottom,\s*0px\)\)\s*\);[^}]*\}/s,
    );
    expect(css).toMatch(
      /@media\s*\(min-width:\s*48rem\)\s*\{\s*html:has\(\[data-sticky-shell\]\)\s*\{\s*scroll-padding-bottom:\s*var\(--sticky-shell-scroll-padding-bottom,\s*0px\);\s*\}\s*\}/s,
    );
    expect(css).toMatch(
      /\[data-sticky-shell\]\s+\[data-sticky-toast-stack\]\s*\{\s*bottom:\s*var\(\s*--sticky-shell-toast-bottom,\s*calc\(5rem\s*\+\s*env\(safe-area-inset-bottom,\s*0px\)\)\s*\);\s*\}/s,
    );
    expect(css).toMatch(
      /\[data-sticky-shell\]\s+\[role=["']switch["']\]\s*\{\s*scroll-margin-block:\s*var\(--sticky-shell-switch-scroll-margin,\s*4rem\);\s*\}/s,
    );
    expect(css).toMatch(
      /\[data-sticky-shell\]\[data-sticky-demoted=['"]true['"]\]\s*>\s*header,\s*\[data-sticky-shell\]\[data-sticky-demoted=['"]true['"]\]\s*>\s*nav\s*\{\s*position:\s*static;\s*\}/s,
    );
    expect(css).toMatch(
      /\[data-sticky-shell\]\s+#main-content\s*\{\s*scroll-padding-top:\s*var\(--sticky-shell-main-scroll-padding-top,\s*1rem\);\s*scroll-padding-bottom:\s*var\(--sticky-shell-main-scroll-padding-bottom,\s*1rem\);\s*\}/s,
    );
    expect(css).toMatch(
      /\[data-sticky-shell\]\[data-sticky-demoted=['"]true['"]\]\s+\[data-sticky-toast-stack\]\s*\{[^}]*position:\s*static;[^}]*\}/s,
    );
    expect(css).toMatch(
      /@media\s*\(max-height:\s*20rem\)\s*\{[\s\S]*?\[data-sticky-shell\]\s+#main-content\s*\{[^}]*overflow-y:\s*visible;[\s\S]*?\[data-sticky-shell\]\s+\[data-sticky-toast-stack\]\s*\{[^}]*position:\s*static;/,
    );
    expect(css).not.toMatch(/(?:^|\n)\s*html\s*\{[^}]*scroll-padding/s);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("computes dynamic scroll-padding, toast anchoring, and < 160px clear-viewport demotion", () => {
    const mobileBaseline = computeStickyShellMetrics({
      viewportHeight: 812,
      headerHeight: 65,
      mobileNavHeight: 65,
      toastHeight: 0,
      toastActive: false,
    });
    expect(mobileBaseline).toEqual({
      demoted: false,
      clearViewportHeight: 682,
      scrollPaddingTopPx: 80,
      scrollPaddingBottomPx: 80,
      toastOffsetPx: 77,
    });

    const wrappedHeaderWithToast = computeStickyShellMetrics({
      viewportHeight: 800,
      headerHeight: 118,
      mobileNavHeight: 0,
      toastHeight: 74,
      toastActive: true,
    });
    expect(wrappedHeaderWithToast).toEqual({
      demoted: false,
      clearViewportHeight: 596,
      scrollPaddingTopPx: 133,
      scrollPaddingBottomPx: 101,
      toastOffsetPx: 12,
    });

    const cramped320At200 = computeStickyShellMetrics({
      viewportHeight: 568,
      headerHeight: 164,
      mobileNavHeight: 252,
      toastHeight: 0,
      toastActive: false,
    });
    expect(cramped320At200.clearViewportHeight).toBeLessThan(MIN_CLEAR_VIEWPORT_HEIGHT_PX);
    expect(cramped320At200).toEqual({
      demoted: true,
      clearViewportHeight: 152,
      scrollPaddingTopPx: 0,
      scrollPaddingBottomPx: 0,
      toastOffsetPx: 0,
    });

    // 320x256 short-viewport reflow (max-height: 20rem) always demotes even if desktop/static chrome leaves >= 160px
    const short320x256 = computeStickyShellMetrics({
      viewportHeight: 256,
      headerHeight: 65,
      mobileNavHeight: 0,
      toastHeight: 0,
      toastActive: false,
      shortViewport: true,
    });
    expect(short320x256).toEqual({
      demoted: true,
      clearViewportHeight: 191,
      scrollPaddingTopPx: 0,
      scrollPaddingBottomPx: 0,
      toastOffsetPx: 0,
    });

    // Bounded inner #main-content scrollport (#386 consolidation): avoids double-counting <header> and clamps to 50%
    expect(
      computeInnerScrollportPadding({
        scrollportTop: 65,
        scrollportBottom: 779,
        scrollportHeight: 714,
        topObstructionBottom: 65,
        bottomObstructionTop: 779,
        demoted: false,
      }),
    ).toEqual({
      scrollPaddingTopPx: 16,
      scrollPaddingBottomPx: 16,
    });

    expect(
      computeInnerScrollportPadding({
        scrollportTop: 65,
        scrollportBottom: 335,
        scrollportHeight: 270,
        topObstructionBottom: 245,
        bottomObstructionTop: 335,
        demoted: false,
      }),
    ).toEqual({
      scrollPaddingTopPx: 135,
      scrollPaddingBottomPx: 16,
    });
  });

  it("syncs CSS custom properties via ResizeObserver, preserves 5rem fallbacks without ResizeObserver, and cleans up on destroy", () => {
    type RectBox = {
      top: number;
      left: number;
      width: number;
      height: number;
      right: number;
      bottom: number;
    };

    const makeBox = (top: number, left: number, width: number, height: number): RectBox => ({
      top,
      left,
      width,
      height,
      right: left + width,
      bottom: top + height,
    });

    const makeStyle = () => {
      const store = new Map<string, string>();
      return {
        display: "block",
        visibility: "visible",
        setProperty: (key: string, val: string) => {
          store.set(key, val);
        },
        removeProperty: (key: string) => {
          store.delete(key);
        },
        getPropertyValue: (key: string) => store.get(key) ?? "",
      };
    };

    const rootStyle = makeStyle();
    let headerRect = makeBox(0, 0, 375, 65);
    let navRect = makeBox(747, 0, 375, 65);
    let toastRect = makeBox(671, 16, 343, 64);
    let focusTargetRect = makeBox(96, 200, 140, 40);
    let toastMounted = false;
    let activeEl: unknown = null;

    const attrs = new Map<string, string>();
    const listeners = new Map<string, Set<() => void>>();

    const headerEl = {
      hasAttribute: () => false,
      contains: () => false,
      getBoundingClientRect: () => headerRect,
    } as unknown as HTMLElement;

    const navEl = {
      hasAttribute: () => false,
      contains: () => false,
      getBoundingClientRect: () => navRect,
    } as unknown as HTMLElement;

    let shellNode: HTMLElement;

    const toastEl = {
      hasAttribute: () => false,
      contains: (el: unknown) => el === toastEl,
      closest: () => shellNode,
      getBoundingClientRect: () => toastRect,
    } as unknown as HTMLElement;

    const focusBtn = {
      getBoundingClientRect: () => focusTargetRect,
      closest: () => null,
    } as unknown as HTMLElement;

    shellNode = {
      style: makeStyle(),
      setAttribute: (name: string, val: string) => attrs.set(name, val),
      removeAttribute: (name: string) => attrs.delete(name),
      getAttribute: (name: string) => attrs.get(name) ?? null,
      contains: (el: unknown) => el === focusBtn || el === toastEl,
      querySelector: (selector: string) => {
        if (selector === ":scope > header") return headerEl;
        if (selector === ':scope > nav[aria-label="Mobile navigation"]') return navEl;
        if (selector === "[data-sticky-toast-stack]") return toastMounted ? toastEl : null;
        return null;
      },
      addEventListener: (type: string, cb: () => void) => {
        if (!listeners.has(type)) listeners.set(type, new Set());
        listeners.get(type)!.add(cb);
      },
      removeEventListener: (type: string, cb: () => void) => {
        listeners.get(type)?.delete(cb);
      },
    } as unknown as HTMLElement;

    const winListeners = new Map<string, Set<() => void>>();
    let viewportHeight = 812;

    vi.stubGlobal("window", {
      get innerHeight() {
        return viewportHeight;
      },
      addEventListener: (type: string, cb: () => void) => {
        if (!winListeners.has(type)) winListeners.set(type, new Set());
        winListeners.get(type)!.add(cb);
      },
      removeEventListener: (type: string, cb: () => void) => {
        winListeners.get(type)?.delete(cb);
      },
    });
    vi.stubGlobal("document", {
      documentElement: { style: rootStyle },
      get activeElement() {
        return activeEl;
      },
    });
    vi.stubGlobal("getComputedStyle", () => ({ display: "block", visibility: "visible" }));

    // 1. Without ResizeObserver, CSS custom properties stay unset so 5rem layout.css fallbacks remain active.
    vi.stubGlobal("ResizeObserver", undefined);
    const fallbackAction = stickyShell(shellNode, { toastActive: false });
    expect(rootStyle.getPropertyValue(ROOT_SCROLL_PADDING_TOP_VAR)).toBe("");
    expect(rootStyle.getPropertyValue(ROOT_SCROLL_PADDING_BOTTOM_VAR)).toBe("");
    fallbackAction.destroy();

    // 2. With ResizeObserver, live header/nav/toast measurements sync root scroll-padding and toast offset.
    const resizeCallbacks: Array<() => void> = [];
    let disconnected = false;
    class FakeResizeObserver {
      private cb: () => void;
      constructor(cb: () => void) {
        this.cb = cb;
        resizeCallbacks.push(cb);
      }
      observe() {}
      unobserve() {}
      disconnect() {
        disconnected = true;
      }
    }
    vi.stubGlobal("ResizeObserver", FakeResizeObserver);

    const action = stickyShell(shellNode, { toastActive: false });
    expect(rootStyle.getPropertyValue(ROOT_SCROLL_PADDING_TOP_VAR)).toBe(
      "calc(80px + env(safe-area-inset-top, 0px))",
    );
    expect(rootStyle.getPropertyValue(ROOT_SCROLL_PADDING_BOTTOM_VAR)).toBe("80px");
    expect(shellNode.style.getPropertyValue(SHELL_TOAST_BOTTOM_VAR)).toBe(
      "77px",
    );

    // Wrapped header updates scroll-padding-top; a mounted toast stack updates scroll-padding-bottom
    headerRect = makeBox(0, 0, 375, 112);
    toastMounted = true;
    toastRect = makeBox(665, 16, 343, 70);
    action.update({ toastActive: true, toastKey: "undo:101" });
    const toastAction = stickyShellToast(toastEl);
    resizeCallbacks[0]();

    expect(shellNode.style.getPropertyValue(SHELL_TOAST_BOTTOM_VAR)).toBe(
      "77px",
    );
    expect(rootStyle.getPropertyValue(ROOT_SCROLL_PADDING_TOP_VAR)).toBe(
      "calc(127px + env(safe-area-inset-top, 0px))",
    );
    expect(rootStyle.getPropertyValue(ROOT_SCROLL_PADDING_BOTTOM_VAR)).toBe("162px");

    // Focusing a control overlapping the resting toast lifts the toast above the focused control
    focusTargetRect = makeBox(680, 200, 140, 44);
    activeEl = focusBtn;
    for (const cb of listeners.get("focusin") ?? []) cb();
    expect(shellNode.style.getPropertyValue(SHELL_TOAST_BOTTOM_VAR)).toBe(
      "144px",
    );

    // Cramped viewport (< 160px clear height) demotes shell to static flow and zeroes scroll-padding
    activeEl = null;
    toastMounted = false;
    toastAction.destroy();
    viewportHeight = 568;
    headerRect = makeBox(0, 0, 320, 170);
    navRect = makeBox(316, 0, 320, 252);
    action.update({ toastActive: false, toastKey: "" });
    expect(shellNode.getAttribute("data-sticky-demoted")).toBe("true");
    expect(rootStyle.getPropertyValue(ROOT_SCROLL_PADDING_TOP_VAR)).toBe("0px");
    expect(rootStyle.getPropertyValue(ROOT_SCROLL_PADDING_BOTTOM_VAR)).toBe("0px");

    // Cleanup removes custom properties, attributes, and disconnects ResizeObserver
    action.destroy();
    expect(disconnected).toBe(true);
    expect(shellNode.getAttribute("data-sticky-demoted")).toBeNull();
    expect(rootStyle.getPropertyValue(ROOT_SCROLL_PADDING_TOP_VAR)).toBe("");
    expect(rootStyle.getPropertyValue(ROOT_SCROLL_PADDING_BOTTOM_VAR)).toBe("");
  });

  it("ignores leaving [inert] toast cards during out:fly transitions and keeps focused <main> controls clear on undemotion", () => {
    const makeBox = (top: number, left: number, width: number, height: number) => ({
      top,
      left,
      width,
      height,
      right: left + width,
      bottom: top + height,
    });
    const makeStyle = () => {
      const store = new Map<string, string>();
      return {
        display: "block",
        visibility: "visible",
        rowGap: "12px",
        gap: "12px",
        setProperty: (key: string, val: string) => store.set(key, val),
        removeProperty: (key: string) => store.delete(key),
        getPropertyValue: (key: string) => store.get(key) ?? "",
      };
    };

    const rootStyle = makeStyle();
    const attrs = new Map<string, string>();
    let headerRect = makeBox(0, 0, 1280, 337);
    let navRect = makeBox(0, 0, 0, 0);
    let scrollY = 1378;
    let focusTop = 666;
    const scrollDeltas: number[] = [];

    const leavingCard = {
      hasAttribute: (attr: string) => attr === "inert",
      children: [],
      getBoundingClientRect: () => makeBox(349, 760, 480, 195),
    } as unknown as HTMLElement;
    const activeCard = {
      hasAttribute: () => false,
      children: [],
      querySelector: () => null,
      getBoundingClientRect: () => makeBox(556, 760, 480, 195),
    } as unknown as HTMLElement;

    let toastChildren: HTMLElement[] = [leavingCard, activeCard];
    let stackedToastHeight = 389;

    const toastEl = {
      hasAttribute: () => false,
      children: {
        get length() {
          return toastChildren.length;
        },
        [Symbol.iterator]: () => toastChildren[Symbol.iterator](),
      },
      contains: () => false,
      querySelector: (sel: string) => (sel === "[inert]" ? toastChildren.find((c) => c.hasAttribute("inert")) ?? null : null),
      getBoundingClientRect: () => makeBox(349, 760, 480, stackedToastHeight),
    } as unknown as HTMLElement;

    const focusBtn = {
      getBoundingClientRect: () => makeBox(focusTop, 120, 160, 80),
      closest: () => null,
    } as unknown as HTMLElement;

    let activeEl: unknown = null;
    const headerEl = {
      hasAttribute: () => false,
      contains: () => false,
      getBoundingClientRect: () => headerRect,
    } as unknown as HTMLElement;
    const navEl = {
      hasAttribute: () => false,
      contains: () => false,
      getBoundingClientRect: () => navRect,
    } as unknown as HTMLElement;

    const shellNode = {
      style: makeStyle(),
      setAttribute: (name: string, val: string) => {
        attrs.set(name, val);
      },
      removeAttribute: (name: string) => {
        const wasDemoted = attrs.get("data-sticky-demoted") === "true";
        attrs.delete(name);
        if (name === "data-sticky-demoted" && wasDemoted) {
          // Removing static toast from flow shifts <main> controls upward.
          focusTop -= 389;
        }
      },
      getAttribute: (name: string) => attrs.get(name) ?? null,
      contains: (el: unknown) => el === focusBtn || el === toastEl,
      querySelector: (selector: string) => {
        if (selector === ":scope > header") return headerEl;
        if (selector === ':scope > nav[aria-label="Mobile navigation"]') return navEl;
        if (selector === "[data-sticky-toast-stack]") return toastEl;
        return null;
      },
      addEventListener: () => {},
      removeEventListener: () => {},
    } as unknown as HTMLElement;

    vi.stubGlobal("window", {
      innerHeight: 800,
      get scrollY() {
        return scrollY;
      },
      scrollBy: (_x: number, dy: number) => {
        scrollDeltas.push(dy);
        scrollY = Math.max(0, scrollY + dy);
        focusTop -= dy;
      },
      addEventListener: () => {},
      removeEventListener: () => {},
    });
    vi.stubGlobal("document", {
      documentElement: { style: rootStyle },
      get activeElement() {
        return activeEl;
      },
    });
    vi.stubGlobal("getComputedStyle", () => ({
      display: "block",
      visibility: "visible",
      rowGap: "12px",
      gap: "12px",
    }));
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );

    // 1. Even while an outgoing [inert] toast card temporarily doubles stack DOM height to 389px,
    // stickyShell measures only the active 195px card and avoids false < 160px demotion.
    const action = stickyShell(shellNode, { toastActive: true });
    expect(shellNode.getAttribute("data-sticky-demoted")).toBeNull();
    expect(rootStyle.getPropertyValue(ROOT_SCROLL_PADDING_TOP_VAR)).toBe(
      "calc(352px + env(safe-area-inset-top, 0px))",
    );
    expect(rootStyle.getPropertyValue(ROOT_SCROLL_PADDING_BOTTOM_VAR)).toBe("222px");

    // 2. When genuinely demoted (two live active toast cards = 402px) and then one dismisses,
    // stickyShell scrolls upward so a focused <main> control is not stranded behind the sticky header.
    const secondLiveCard = {
      hasAttribute: () => false,
      children: [],
      querySelector: () => null,
      getBoundingClientRect: () => makeBox(556, 760, 480, 195),
    } as unknown as HTMLElement;
    toastChildren = [activeCard, secondLiveCard];
    stackedToastHeight = 402;
    action.update({ toastActive: true, toastKey: "two-live" });
    expect(shellNode.getAttribute("data-sticky-demoted")).toBe("true");

    activeEl = focusBtn;
    focusTop = 666;
    toastChildren = [leavingCard, activeCard];
    action.update({ toastActive: true, toastKey: "one-live" });
    expect(shellNode.getAttribute("data-sticky-demoted")).toBeNull();
    expect(scrollDeltas.length).toBe(1);
    expect(scrollDeltas[0]).toBeLessThan(0);
    expect(focusTop).toBeGreaterThanOrEqual(352);

    action.destroy();
  });

  it("keeps a single ResizeObserver owner across subscribers, unobserves detached toasts, and tears down cleanly without post-destroy leaks", () => {
    const makeBox = (top: number, left: number, width: number, height: number) => ({
      top,
      left,
      width,
      height,
      right: left + width,
      bottom: top + height,
    });
    const makeStyle = () => {
      const store = new Map<string, string>();
      return {
        display: "block",
        visibility: "visible",
        overflowY: "visible",
        setProperty: (key: string, val: string) => store.set(key, val),
        removeProperty: (key: string) => store.delete(key),
        getPropertyValue: (key: string) => store.get(key) ?? "",
      };
    };

    const rootStyle = makeStyle();
    const attrs = new Map<string, string>();
    const winListeners = new Map<string, Set<() => void>>();
    const vvListeners = new Map<string, Set<() => void>>();
    const shellListeners = new Map<string, Set<() => void>>();

    let shellNode: HTMLElement;
    const headerRowEl = {
      closest: (sel: string) => (sel === "[data-sticky-shell]" ? shellNode : null),
    } as unknown as HTMLElement;
    const headerEl = {
      hasAttribute: () => false,
      contains: (el: unknown) => el === headerRowEl,
      getBoundingClientRect: () => makeBox(0, 0, 390, 68),
    } as unknown as HTMLElement;
    const mainEl = {
      style: makeStyle(),
      clientHeight: 710,
      scrollHeight: 1600,
      scrollTop: 0,
      hasAttribute: () => false,
      contains: () => false,
      getBoundingClientRect: () => makeBox(68, 0, 390, 710),
    } as unknown as HTMLElement;
    const navEl = {
      hasAttribute: () => false,
      contains: () => false,
      getBoundingClientRect: () => makeBox(778, 0, 390, 66),
    } as unknown as HTMLElement;
    const undoCard = {
      hasAttribute: () => false,
      children: [],
      getBoundingClientRect: () => makeBox(80, 16, 358, 72),
    } as unknown as HTMLElement;

    let toastMounted = false;
    const toastEl = {
      hasAttribute: () => false,
      children: {
        get length() {
          return toastMounted ? 1 : 0;
        },
        [Symbol.iterator]: () => (toastMounted ? [undoCard] : [])[Symbol.iterator](),
      },
      contains: () => false,
      closest: (sel: string) => (sel === "[data-sticky-shell]" ? shellNode : null),
      querySelector: () => null,
      getBoundingClientRect: () => makeBox(80, 16, 358, 72),
    } as unknown as HTMLElement;

    shellNode = {
      style: makeStyle(),
      hasAttribute: (name: string) => name === "data-sticky-shell" || attrs.has(name),
      setAttribute: (name: string, val: string) => attrs.set(name, val),
      removeAttribute: (name: string) => attrs.delete(name),
      getAttribute: (name: string) => attrs.get(name) ?? null,
      contains: (el: unknown) => el === headerRowEl || el === toastEl,
      querySelector: (selector: string) => {
        if (selector === ":scope > header") return headerEl;
        if (selector === "#main-content") return mainEl;
        if (selector === ':scope > nav[aria-label="Mobile navigation"]') return navEl;
        if (selector === "[data-sticky-toast-stack]") return toastMounted ? toastEl : null;
        return null;
      },
      addEventListener: (type: string, cb: () => void) => {
        if (!shellListeners.has(type)) shellListeners.set(type, new Set());
        shellListeners.get(type)!.add(cb);
      },
      removeEventListener: (type: string, cb: () => void) => {
        shellListeners.get(type)?.delete(cb);
      },
    } as unknown as HTMLElement;

    vi.stubGlobal("window", {
      innerHeight: 844,
      matchMedia: () => ({ matches: false }),
      visualViewport: {
        addEventListener: (type: string, cb: () => void) => {
          if (!vvListeners.has(type)) vvListeners.set(type, new Set());
          vvListeners.get(type)!.add(cb);
        },
        removeEventListener: (type: string, cb: () => void) => {
          vvListeners.get(type)?.delete(cb);
        },
      },
      addEventListener: (type: string, cb: () => void) => {
        if (!winListeners.has(type)) winListeners.set(type, new Set());
        winListeners.get(type)!.add(cb);
      },
      removeEventListener: (type: string, cb: () => void) => {
        winListeners.get(type)?.delete(cb);
      },
    });
    vi.stubGlobal("document", {
      documentElement: { style: rootStyle },
      activeElement: null,
      querySelector: (sel: string) => (sel === "[data-sticky-shell]" ? shellNode : null),
    });
    vi.stubGlobal("getComputedStyle", () => ({
      display: "block",
      visibility: "visible",
      overflowY: "visible",
      position: "sticky",
    }));

    const observerInstances: Array<{
      cb: () => void;
      observed: Set<Element>;
      unobserved: Element[];
      disconnected: boolean;
    }> = [];
    vi.stubGlobal(
      "ResizeObserver",
      class {
        record: (typeof observerInstances)[number];
        constructor(cb: () => void) {
          this.record = {
            cb,
            observed: new Set(),
            unobserved: [],
            disconnected: false,
          };
          observerInstances.push(this.record);
        }
        observe(el: Element) {
          this.record.observed.add(el);
        }
        unobserve(el: Element) {
          this.record.observed.delete(el);
          this.record.unobserved.push(el);
        }
        disconnect() {
          this.record.observed.clear();
          this.record.disconnected = true;
        }
      },
    );

    const action = stickyShell(shellNode, { toastActive: false });
    expect(observerInstances).toHaveLength(1);
    expect(observerInstances[0].observed.has(headerEl)).toBe(true);
    expect(observerInstances[0].observed.has(mainEl)).toBe(true);
    expect(observerInstances[0].observed.has(navEl)).toBe(true);

    // Subscribing (like compact ThemePicker) reuses the single shell ResizeObserver instead of creating a second one.
    const snapshots: Array<{ headerBottom: number; mobileNavTop: number; toastActive: boolean }> = [];
    const unsubscribe = subscribeStickyShell(headerRowEl, (snap) => {
      snapshots.push({
        headerBottom: snap.headerBottom,
        mobileNavTop: snap.mobileNavTop,
        toastActive: snap.toastActive,
      });
    });
    expect(observerInstances).toHaveLength(1);
    expect(snapshots).toEqual([{ headerBottom: 68, mobileNavTop: 778, toastActive: false }]);

    // Mounting toast observes toast stack + active child on the same single observer; unmounting unobserves both.
    toastMounted = true;
    action.update({ toastActive: true, toastKey: "undo:1" });
    const toastAction = stickyShellToast(toastEl);
    expect(observerInstances).toHaveLength(1);
    expect(observerInstances[0].observed.has(toastEl)).toBe(true);
    expect(observerInstances[0].observed.has(undoCard)).toBe(true);
    expect(snapshots.at(-1)?.toastActive).toBe(true);

    toastMounted = false;
    toastAction.destroy();
    action.update({ toastActive: false, toastKey: "" });
    expect(observerInstances[0].unobserved).toContain(toastEl);
    expect(observerInstances[0].unobserved).toContain(undoCard);
    expect(observerInstances[0].observed.has(headerEl)).toBe(true);

    unsubscribe();

    // Re-mount toast and destroy parent shell BEFORE child toast action + fire stale ResizeObserver callback:
    // teardown must disconnect, remove all listeners/vars, and ignore any late callbacks.
    toastMounted = true;
    const lateToastAction = stickyShellToast(toastEl);
    action.destroy();
    observerInstances[0].cb();
    lateToastAction.destroy();

    expect(observerInstances[0].disconnected).toBe(true);
    expect(winListeners.get("resize")?.size ?? 0).toBe(0);
    expect(vvListeners.get("resize")?.size ?? 0).toBe(0);
    expect(shellListeners.get("focusin")?.size ?? 0).toBe(0);
    expect(shellListeners.get("focusout")?.size ?? 0).toBe(0);
    expect(rootStyle.getPropertyValue(ROOT_SCROLL_PADDING_TOP_VAR)).toBe("");
    expect(rootStyle.getPropertyValue(ROOT_SCROLL_PADDING_BOTTOM_VAR)).toBe("");
    expect(shellNode.style.getPropertyValue(SHELL_TOAST_BOTTOM_VAR)).toBe("");
    expect(shellNode.style.getPropertyValue(SHELL_HEADER_BOTTOM_VAR)).toBe("");
    expect(shellNode.style.getPropertyValue(SHELL_NAV_TOP_VAR)).toBe("");
    expect(shellNode.style.getPropertyValue(MAIN_SCROLL_PADDING_TOP_VAR)).toBe("");
    expect(shellNode.style.getPropertyValue(MAIN_SCROLL_PADDING_BOTTOM_VAR)).toBe("");

    // Standalone observeStickyElements teardown also disconnects and blocks post-cleanup callbacks.
    let standaloneCalls = 0;
    const stopStandalone = observeStickyElements([headerEl], () => {
      standaloneCalls += 1;
    });
    expect(standaloneCalls).toBe(1);
    expect(observerInstances).toHaveLength(2);
    stopStandalone();
    observerInstances[1].cb();
    expect(observerInstances[1].disconnected).toBe(true);
    expect(standaloneCalls).toBe(1);
  });

  it("clears programmatic focus jumps with a visible toast across document and bounded #main-content scrollports and honors prefers-reduced-motion", () => {
    const makeBox = (top: number, left: number, width: number, height: number) => ({
      top,
      left,
      width,
      height,
      right: left + width,
      bottom: top + height,
    });
    const makeStyle = () => {
      const store = new Map<string, string>();
      return {
        display: "block",
        visibility: "visible",
        setProperty: (key: string, val: string) => store.set(key, val),
        removeProperty: (key: string) => store.delete(key),
        getPropertyValue: (key: string) => store.get(key) ?? "",
      };
    };

    const rootStyle = makeStyle();
    const shellListeners = new Map<string, Set<() => void>>();
    let reducedMotion = false;
    let shortViewport = false;
    let mainOverflowY = "visible";
    let scrollY = 420;
    let focusTop = 700;
    let focusLeft = 24;
    let activeEl: unknown = null;

    let shellNode: HTMLElement;
    const headerEl = {
      hasAttribute: () => false,
      contains: () => false,
      getBoundingClientRect: () => makeBox(0, 0, 390, 65),
    } as unknown as HTMLElement;
    const mainEl = {
      style: makeStyle(),
      clientHeight: 714,
      scrollHeight: 2000,
      scrollTop: 360,
      hasAttribute: () => false,
      contains: () => true,
      getBoundingClientRect: () => makeBox(65, 0, 390, 714),
    } as unknown as HTMLElement;
    const navEl = {
      hasAttribute: () => false,
      contains: () => false,
      getBoundingClientRect: () => makeBox(779, 0, 390, 65),
    } as unknown as HTMLElement;
    const toastEl = {
      hasAttribute: () => false,
      children: [],
      contains: () => false,
      querySelector: () => null,
      getBoundingClientRect: () => makeBox(687, 16, 343, 80),
    } as unknown as HTMLElement;

    const scrollIntoViewCalls: ScrollIntoViewOptions[] = [];
    const focusBtn = {
      getBoundingClientRect: () => makeBox(focusTop, focusLeft, 160, 44),
      closest: (sel: string) => (sel === "[data-sticky-shell]" ? shellNode : null),
      scrollIntoView: (opts: ScrollIntoViewOptions) => {
        scrollIntoViewCalls.push(opts);
      },
      focus: () => {
        activeEl = focusBtn;
        for (const cb of shellListeners.get("focusin") ?? []) cb();
      },
    } as unknown as HTMLElement;

    shellNode = {
      style: makeStyle(),
      hasAttribute: (name: string) => name === "data-sticky-shell",
      setAttribute: () => {},
      removeAttribute: () => {},
      getAttribute: () => null,
      contains: (el: unknown) => el === focusBtn || el === mainEl,
      querySelector: (selector: string) => {
        if (selector === ":scope > header") return headerEl;
        if (selector === "#main-content") return mainEl;
        if (selector === ':scope > nav[aria-label="Mobile navigation"]') return navEl;
        if (selector === "[data-sticky-toast-stack]") return toastEl;
        return null;
      },
      addEventListener: (type: string, cb: () => void) => {
        if (!shellListeners.has(type)) shellListeners.set(type, new Set());
        shellListeners.get(type)!.add(cb);
      },
      removeEventListener: (type: string, cb: () => void) => {
        shellListeners.get(type)?.delete(cb);
      },
    } as unknown as HTMLElement;

    vi.stubGlobal("window", {
      innerHeight: 844,
      get scrollY() {
        return scrollY;
      },
      scrollBy: (_x: number, dy: number) => {
        scrollY = Math.max(0, scrollY + dy);
        focusTop -= dy;
      },
      scrollTo: (x: number, y: number) => {
        if (x === 0 && y === 0) scrollY = 0;
      },
      matchMedia: (query: string) => ({
        matches:
          (query === "(prefers-reduced-motion: reduce)" && reducedMotion) ||
          (query === "(max-height: 20rem)" && shortViewport),
      }),
      addEventListener: () => {},
      removeEventListener: () => {},
    });
    vi.stubGlobal("document", {
      documentElement: { style: rootStyle },
      get activeElement() {
        return activeEl;
      },
      getElementById: (id: string) => (id === "main-content" ? mainEl : null),
      querySelector: (sel: string) => (sel === "[data-sticky-shell]" ? shellNode : null),
    });
    vi.stubGlobal("getComputedStyle", (el: unknown) => ({
      display: "block",
      visibility: "visible",
      position: el === navEl && mainOverflowY === "auto" ? "static" : "sticky",
      overflowY: el === mainEl ? mainOverflowY : "visible",
    }));
    vi.stubGlobal(
      "ResizeObserver",
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    );

    const action = stickyShell(shellNode, { toastActive: true });

    // 1. Document scroll: focus behind the visible toast scrolls the control above it
    focusBtn.focus({ preventScroll: true });
    expect(focusTop + 44).toBeLessThanOrEqual(687);

    // 2. A control beside the toast stays put, and only has to clear the mobile <nav>
    focusLeft = 380;
    focusTop = 700;
    focusBtn.focus({ preventScroll: true });
    expect(focusTop).toBe(700);
    focusTop = 760; // bottom = 804 > navTop (779)
    focusBtn.focus({ preventScroll: true });
    expect(focusTop + 44).toBeLessThanOrEqual(779);
    expect(focusTop + 44).toBeGreaterThan(687);

    // Focus behind the sticky header scrolls the control below it
    focusLeft = 24;
    focusTop = 20;
    focusBtn.focus({ preventScroll: true });
    expect(focusTop).toBeGreaterThanOrEqual(80);

    // 3. Bounded #main-content scrollport (#386): focus behind the visible toast adjusts mainEl.scrollTop
    mainOverflowY = "auto";
    mainEl.scrollTop = 300;
    focusTop = 700;
    action.update({ toastActive: true, toastKey: "inner-scrollport" });
    expect(shellNode.style.getPropertyValue(MAIN_SCROLL_PADDING_BOTTOM_VAR)).toBe("107px");
    focusBtn.focus({ preventScroll: true });
    expect(mainEl.scrollTop).toBeGreaterThan(300);

    // 4. scrollIntoStickyShellView honors prefers-reduced-motion (smooth -> auto) and resetStickyShellScrollTop resets both scrollers
    const scrollYBeforeSmooth = scrollY;
    focusTop = 90;
    reducedMotion = false;
    scrollIntoStickyShellView(focusBtn);
    expect(scrollIntoViewCalls.at(-1)).toEqual({ behavior: "smooth", block: "start" });
    // Synchronous focusin during smooth scrollIntoView must not cancel smooth scroll via window.scrollBy
    expect(scrollY).toBe(scrollYBeforeSmooth);

    reducedMotion = true;
    scrollIntoStickyShellView(focusBtn);
    expect(scrollIntoViewCalls.at(-1)).toEqual({ behavior: "auto", block: "start" });

    resetStickyShellScrollTop(shellNode);
    expect(mainEl.scrollTop).toBe(0);
    expect(scrollY).toBe(0);

    action.destroy();
  });
});
