import type { ChildProcess } from "node:child_process";
import {
  chmodSync,
  existsSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  rmSync,
  writeFileSync,
} from "node:fs";
import { stripTypeScriptTypes } from "node:module";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { Readable, Writable } from "node:stream";
import { fileURLToPath } from "node:url";
import {
  afterAll,
  afterEach,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";
import {
  findChromeBinary,
  resolveChromeBinary,
  spawnIsolatedChrome,
} from "../test-chrome";
import { isFocusableTarget, modalFocus, resolveFocusTarget } from "./modal-focus";

class FakeElement {
  tagName = "BUTTON";
  open?: boolean;
  parentElement: FakeElement | null = null;
  tabIndex = 0;
  isConnected = true;
  visibility = "visible";
  rectCount = 1;
  inertOrHiddenAncestor = false;
  attributes = new Map<string, string>();
  listeners = new Map<string, Set<EventListener>>();
  children: FakeElement[] = [];

  hasAttribute(name: string) {
    return this.attributes.has(name);
  }

  setAttribute(name: string, value: string) {
    this.attributes.set(name, value);
    if (name === "tabindex") this.tabIndex = Number(value);
  }

  getClientRects() {
    return Array.from({ length: this.rectCount }, () => ({}));
  }

  closest(selector: string) {
    if (selector.includes("inert") && this.inertOrHiddenAncestor) return {};
    return null;
  }

  contains(target: unknown) {
    return target === this || this.children.includes(target as FakeElement);
  }

  querySelector(selector: string) {
    if (selector === "[data-modal-initial-focus]") {
      return (
        this.children.find((child) =>
          child.hasAttribute("data-modal-initial-focus"),
        ) ?? null
      );
    }
    if (selector === "[autofocus]") {
      return (
        this.children.find((child) => child.hasAttribute("autofocus")) ?? null
      );
    }
    return null;
  }

  querySelectorAll() {
    return this.children;
  }

  focus = vi.fn(() => {
    fakeDocument.activeElement = this;
  });

  addEventListener(type: string, listener: EventListener) {
    if (!this.listeners.has(type)) this.listeners.set(type, new Set());
    this.listeners.get(type)!.add(listener);
  }

  removeEventListener(type: string, listener: EventListener) {
    this.listeners.get(type)?.delete(listener);
  }

  dispatchKeydown(init: { key: string; shiftKey?: boolean }) {
    const event = {
      key: init.key,
      shiftKey: Boolean(init.shiftKey),
      preventDefault: vi.fn(),
    };
    for (const listener of this.listeners.get("keydown") ?? []) {
      listener(event as unknown as Event);
    }
    return event;
  }
}

let fakeDocument: {
  activeElement: FakeElement | null;
  body: { style: { overflow: string } };
  listeners: Map<string, Set<EventListener>>;
  addEventListener: (type: string, listener: EventListener) => void;
  removeEventListener: (type: string, listener: EventListener) => void;
};

function createDialogWithControls() {
  const dialog = new FakeElement();
  const initial = new FakeElement();
  initial.setAttribute("data-modal-initial-focus", "");
  const secondary = new FakeElement();
  dialog.children = [initial, secondary];
  return { dialog, initial, secondary };
}

describe("modalFocus", () => {
  beforeEach(() => {
    const listeners = new Map<string, Set<EventListener>>();
    fakeDocument = {
      activeElement: null,
      body: { style: { overflow: "" } },
      listeners,
      addEventListener(type, listener) {
        if (!listeners.has(type)) listeners.set(type, new Set());
        listeners.get(type)!.add(listener);
      },
      removeEventListener(type, listener) {
        listeners.get(type)?.delete(listener);
      },
    };

    vi.stubGlobal("HTMLElement", FakeElement);
    vi.stubGlobal("document", fakeDocument);
    vi.stubGlobal("getComputedStyle", (element: FakeElement) => ({
      visibility: element.visibility,
    }));
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("locks body scroll on mount and restores prior overflow and focus on destroy", () => {
    const trigger = new FakeElement();
    trigger.focus();
    fakeDocument.body.style.overflow = "clip";

    const { dialog, initial, secondary } = createDialogWithControls();
    const handle = modalFocus(dialog as unknown as HTMLElement);

    expect(fakeDocument.body.style.overflow).toBe("hidden");
    expect(fakeDocument.activeElement).toBe(initial);

    secondary.focus();
    const forwardWrap = dialog.dispatchKeydown({ key: "Tab" });
    expect(forwardWrap.preventDefault).toHaveBeenCalledTimes(1);
    expect(fakeDocument.activeElement).toBe(initial);

    handle.destroy();

    expect(fakeDocument.body.style.overflow).toBe("clip");
    expect(fakeDocument.activeElement).toBe(trigger);
    expect(fakeDocument.listeners.get("focusin")?.size ?? 0).toBe(0);
    expect(fakeDocument.listeners.get("keydown")?.size ?? 0).toBe(0);
  });

  it("reference-counts overlapping modals and ignores duplicate destroy calls", () => {
    fakeDocument.body.style.overflow = "auto";
    const firstModal = createDialogWithControls();
    const secondModal = createDialogWithControls();

    const firstHandle = modalFocus(firstModal.dialog as unknown as HTMLElement);
    expect(fakeDocument.body.style.overflow).toBe("hidden");

    const secondHandle = modalFocus(
      secondModal.dialog as unknown as HTMLElement,
    );
    expect(fakeDocument.body.style.overflow).toBe("hidden");

    firstHandle.destroy();
    firstHandle.destroy();
    expect(fakeDocument.body.style.overflow).toBe("hidden");

    secondHandle.destroy();
    expect(fakeDocument.body.style.overflow).toBe("auto");
  });

  it("traps document-level Tab presses when active focus falls outside the dialog", () => {
    const outside = new FakeElement();
    const { dialog, initial, secondary } = createDialogWithControls();
    const handle = modalFocus(dialog as unknown as HTMLElement);

    fakeDocument.activeElement = outside;
    const forwardFromOutside = {
      key: "Tab",
      shiftKey: false,
      target: outside,
      preventDefault: vi.fn(),
    };
    for (const listener of fakeDocument.listeners.get("keydown") ?? []) {
      listener(forwardFromOutside as unknown as Event);
    }
    expect(forwardFromOutside.preventDefault).toHaveBeenCalledTimes(1);
    expect(fakeDocument.activeElement).toBe(initial);

    fakeDocument.activeElement = outside;
    const backwardFromOutside = {
      key: "Tab",
      shiftKey: true,
      target: outside,
      preventDefault: vi.fn(),
    };
    for (const listener of fakeDocument.listeners.get("keydown") ?? []) {
      listener(backwardFromOutside as unknown as Event);
    }
    expect(backwardFromOutside.preventDefault).toHaveBeenCalledTimes(1);
    expect(fakeDocument.activeElement).toBe(secondary);

    handle.destroy();
    expect(fakeDocument.listeners.get("keydown")?.size ?? 0).toBe(0);
  });

  it("restores connected HTMLElement opener on destroy when no fallback is provided even if isFocusableTarget fails", () => {
    const trigger = new FakeElement();
    trigger.rectCount = 0;
    fakeDocument.activeElement = trigger;

    const { dialog, initial } = createDialogWithControls();
    const handle = modalFocus(dialog as unknown as HTMLElement);
    expect(fakeDocument.activeElement).toBe(initial);

    handle.destroy();
    expect(trigger.focus).toHaveBeenCalledWith({ preventScroll: true });
    expect(fakeDocument.activeElement).toBe(trigger);
  });

  it("restores pre-captured opener on destroy even when document.activeElement changed before mount", () => {
    const preImportTrigger = new FakeElement();
    const otherFocused = new FakeElement();
    otherFocused.focus();

    const { dialog, initial } = createDialogWithControls();
    const handle = modalFocus(dialog as unknown as HTMLElement, {
      opener: preImportTrigger as unknown as Element,
    });
    expect(fakeDocument.activeElement).toBe(initial);

    handle.destroy();
    expect(preImportTrigger.focus).toHaveBeenCalledWith({ preventScroll: true });
    expect(fakeDocument.activeElement).toBe(preImportTrigger);
  });

  it("skips controls inside closed details while allowing the summary and open details", () => {
    const details = new FakeElement();
    details.tagName = "DETAILS";
    details.open = false;
    const summary = new FakeElement();
    summary.tagName = "SUMMARY";
    summary.parentElement = details;
    const form = new FakeElement();
    form.tagName = "FORM";
    form.parentElement = details;
    const save = new FakeElement();
    save.parentElement = form;

    expect(isFocusableTarget(save as unknown as Element)).toBe(false);
    expect(isFocusableTarget(summary as unknown as Element)).toBe(true);
    expect(
      resolveFocusTarget([
        save as unknown as HTMLElement,
        summary as unknown as HTMLElement,
      ]),
    ).toBe(summary);

    details.open = true;
    expect(isFocusableTarget(save as unknown as Element)).toBe(true);
    expect(
      resolveFocusTarget([
        save as unknown as HTMLElement,
        summary as unknown as HTMLElement,
      ]),
    ).toBe(save);
  });

  it("resolves fallback targets and honors explicit opener and restoreFocus options", () => {
    const detachedOpener = new FakeElement();
    detachedOpener.isConnected = false;
    const inertCandidate = new FakeElement();
    inertCandidate.inertOrHiddenAncestor = true;
    const activeCardBtn = new FakeElement();
    const heading = new FakeElement();
    heading.setAttribute("tabindex", "-1");

    expect(
      resolveFocusTarget([
        null,
        detachedOpener as unknown as HTMLElement,
        inertCandidate as unknown as HTMLElement,
        () => [activeCardBtn as unknown as HTMLElement, heading as unknown as HTMLElement],
      ]),
    ).toBe(activeCardBtn);

    const { dialog, initial } = createDialogWithControls();
    // Simulate showModal() having already moved document.activeElement inside dialog
    fakeDocument.activeElement = initial;

    const handle = modalFocus(dialog as unknown as HTMLElement, {
      opener: detachedOpener as unknown as Element,
      fallback: () => [
        inertCandidate as unknown as HTMLElement,
        activeCardBtn as unknown as HTMLElement,
      ],
    });
    handle.destroy();
    expect(fakeDocument.activeElement).toBe(activeCardBtn);

    // restoreFocus: false leaves activeElement untouched on destroy
    const keepFocusTarget = new FakeElement();
    const secondDialog = createDialogWithControls();
    const noRestoreHandle = modalFocus(
      secondDialog.dialog as unknown as HTMLElement,
      {
        opener: activeCardBtn as unknown as Element,
        fallback: heading as unknown as HTMLElement,
        restoreFocus: false,
      },
    );
    fakeDocument.activeElement = keepFocusTarget;
    noRestoreHandle.destroy();
    expect(fakeDocument.activeElement).toBe(keepFocusTarget);
  });
});

describe("modalFocus SSR safety", () => {
  it("returns a safe no-op handle when document is unavailable during SSR", () => {
    const ssrNode = { ownerDocument: undefined } as unknown as HTMLElement;
    const handle = modalFocus(ssrNode);
    expect(() => {
      handle.update({ fallback: "#next" });
      handle.destroy();
    }).not.toThrow();
  });
});

describe("test-chrome binary discovery and crash cleanup", () => {
  it("fails closed when CHROME_BIN is missing or when CI=true has no Chrome binary, and resolves PATH and Playwright cache", () => {
    const sandbox = mkdtempSync(join(tmpdir(), "bookward-test-chrome-unit-"));
    try {
      const pathDir = join(sandbox, "bin");
      const pwRoot = join(sandbox, "ms-playwright");
      const pwChromeDir = join(pwRoot, "chromium-1299", "chrome-linux64");
      mkdirSync(pathDir, { recursive: true });
      mkdirSync(pwChromeDir, { recursive: true });

      const pathChrome = join(pathDir, "chromium");
      writeFileSync(pathChrome, "#!/bin/sh\nexit 0\n");
      chmodSync(pathChrome, 0o755);

      const pwChrome = join(pwChromeDir, "chrome");
      writeFileSync(pwChrome, "#!/bin/sh\nexit 0\n");
      chmodSync(pwChrome, 0o755);

      expect(() =>
        findChromeBinary({
          env: { CHROME_BIN: join(sandbox, "missing-chrome"), PATH: pathDir },
          fixedPaths: [pathChrome],
          playwrightRoots: [pwRoot],
        }),
      ).toThrow(/CHROME_BIN/);

      expect(() =>
        findChromeBinary({
          env: { CI: "true", PATH: "" },
          fixedPaths: [],
          playwrightRoots: [join(sandbox, "empty-pw")],
        }),
      ).toThrow(/No Chrome\/Chromium binary found in CI/);

      expect(
        findChromeBinary({
          env: { PATH: "" },
          fixedPaths: [],
          playwrightRoots: [join(sandbox, "empty-pw")],
        }),
      ).toBeNull();

      expect(
        resolveChromeBinary({
          env: { PATH: pathDir },
          fixedPaths: [],
          playwrightRoots: [],
        }),
      ).toBe(pathChrome);

      expect(
        resolveChromeBinary({
          env: { PATH: "" },
          fixedPaths: [],
          playwrightRoots: [pwRoot],
        }),
      ).toBe(pwChrome);
    } finally {
      rmSync(sandbox, { recursive: true, force: true });
    }
  });

  it("cleans up temporary profile directories immediately when Chrome exits during startup", async () => {
    if (!existsSync("/bin/false")) {
      expect(existsSync("/bin/false")).toBe(false);
      return;
    }
    const spawned = spawnIsolatedChrome({
      binary: "/bin/false",
      profilePrefix: "bookward-crash-check-",
      args: ["--headless", "--remote-debugging-pipe", "about:blank"],
      stdio: ["ignore", "ignore", "pipe", "pipe", "pipe"],
    });
    expect(existsSync(spawned.userDataDir)).toBe(true);
    await expect(CdpPipeSession.launch("/bin/false")).rejects.toThrow(
      /Chrome process/,
    );
    await spawned.close();
    expect(existsSync(spawned.userDataDir)).toBe(false);
  });

  it("drains piped stderr so heavy Chromium logging never blocks remote-debugging-pipe traffic", async () => {
    if (!existsSync("/bin/sh")) {
      expect(existsSync("/bin/sh")).toBe(false);
      return;
    }
    const sandbox = mkdtempSync(join(tmpdir(), "bookward-stderr-flood-"));
    try {
      const fakeScript = join(sandbox, "fake-chrome.mjs");
      writeFileSync(
        fakeScript,
        [
          "import { writeSync } from 'node:fs';",
          "const chunk = 'E'.repeat(16384) + '\\n';",
          "for (let i = 0; i < 24; i++) writeSync(2, chunk);",
          "writeSync(4, JSON.stringify({ id: 1, result: { ok: true } }) + '\\0');",
        ].join("\n"),
      );
      const fakeBrowser = join(sandbox, "fake-chrome-bin");
      writeFileSync(
        fakeBrowser,
        `#!/bin/sh\nexec "${process.execPath}" "${fakeScript}"\n`,
      );
      chmodSync(fakeBrowser, 0o755);
      const spawned = spawnIsolatedChrome({
        binary: fakeBrowser,
        profilePrefix: "bookward-stderr-check-",
        args: ["--headless", "--remote-debugging-pipe", "about:blank"],
        stdio: ["ignore", "ignore", "pipe", "pipe", "pipe"],
      });
      try {
        const fromPipe = spawned.proc.stdio[4] as Readable;
        fromPipe.setEncoding("utf8");
        const message = await new Promise<string>((resolveMessage, rejectMessage) => {
          let buf = "";
          const timer = setTimeout(
            () => rejectMessage(new Error("Timed out waiting for fd 4 after stderr flood")),
            3000,
          );
          fromPipe.on("data", (part: string) => {
            buf += part;
            const nul = buf.indexOf("\0");
            if (nul !== -1) {
              clearTimeout(timer);
              resolveMessage(buf.slice(0, nul));
            }
          });
        });
        expect(JSON.parse(message)).toEqual({ id: 1, result: { ok: true } });
      } finally {
        await spawned.close();
      }
      expect(existsSync(spawned.userDataDir)).toBe(false);
    } finally {
      rmSync(sandbox, { recursive: true, force: true });
    }
  });
});

class CdpPipeSession {
  private proc: ChildProcess;
  private toBrowser: Writable;
  private closeProcess: () => Promise<void>;
  private nextId = 1;
  private pending = new Map<
    number,
    { resolve: (value: unknown) => void; reject: (error: Error) => void }
  >();
  private sessionId = "";
  private buffer = "";
  private terminalError: Error | null = null;

  private constructor(proc: ChildProcess, closeProcess: () => Promise<void>) {
    this.proc = proc;
    this.closeProcess = closeProcess;
    this.toBrowser = proc.stdio[3] as Writable;
    const fromBrowser = proc.stdio[4] as Readable;

    this.toBrowser.on("error", () => {});
    fromBrowser.on("error", () => {});

    fromBrowser.setEncoding("utf8");
    fromBrowser.on("data", (chunk: string) => {
      this.buffer += chunk;
      let nulIndex = this.buffer.indexOf("\0");
      while (nulIndex !== -1) {
        const raw = this.buffer.slice(0, nulIndex);
        this.buffer = this.buffer.slice(nulIndex + 1);
        if (raw.trim()) {
          const message = JSON.parse(raw) as {
            id?: number;
            result?: unknown;
            error?: { message?: string };
          };
          if (typeof message.id === "number") {
            const waiter = this.pending.get(message.id);
            if (waiter) {
              this.pending.delete(message.id);
              if (message.error) {
                waiter.reject(new Error(message.error.message ?? "CDP error"));
              } else {
                waiter.resolve(message.result);
              }
            }
          }
        }
        nulIndex = this.buffer.indexOf("\0");
      }
    });

    const rejectPending = (error: Error) => {
      this.terminalError ??= error;
      for (const waiter of this.pending.values()) {
        waiter.reject(this.terminalError);
      }
      this.pending.clear();
    };
    proc.on("error", (err) => {
      rejectPending(new Error(`Chrome process error: ${err.message}`));
    });
    proc.on("exit", () => {
      rejectPending(new Error("Chrome process exited unexpectedly"));
    });
  }

  static async launch(chromeBinary: string): Promise<CdpPipeSession> {
    const { proc, close } = spawnIsolatedChrome({
      binary: chromeBinary,
      profilePrefix: "bookward-modal-focus-",
      args: ["--headless", "--remote-debugging-pipe", "about:blank"],
      stdio: ["ignore", "ignore", "pipe", "pipe", "pipe"],
    });
    const client = new CdpPipeSession(proc, close);
    try {
      const targets = (await client.sendRoot("Target.getTargets")) as {
        targetInfos: Array<{ targetId: string; type: string }>;
      };
      let pageTarget = targets.targetInfos.find((info) => info.type === "page");
      if (!pageTarget) {
        const created = (await client.sendRoot("Target.createTarget", {
          url: "about:blank",
        })) as { targetId: string };
        pageTarget = { targetId: created.targetId, type: "page" };
      }
      const attached = (await client.sendRoot("Target.attachToTarget", {
        targetId: pageTarget.targetId,
        flatten: true,
      })) as { sessionId: string };
      client.sessionId = attached.sessionId;
      await client.send("Page.enable");
      await client.send("Runtime.enable");
      return client;
    } catch (err) {
      await client.close();
      throw err;
    }
  }

  private sendRoot(
    method: string,
    params: Record<string, unknown> = {},
  ): Promise<unknown> {
    return this.sendMessage({ method, params });
  }

  send(method: string, params: Record<string, unknown> = {}): Promise<unknown> {
    return this.sendMessage({ sessionId: this.sessionId, method, params });
  }

  private sendMessage(payload: Record<string, unknown>): Promise<unknown> {
    if (this.terminalError || this.proc.exitCode !== null || this.proc.signalCode !== null) {
      return Promise.reject(
        this.terminalError ?? new Error("Chrome process exited unexpectedly"),
      );
    }
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.toBrowser.write(`${JSON.stringify({ id, ...payload })}\0`, (err) => {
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

  async setHtml(html: string, moduleScript: string): Promise<void> {
    const tree = (await this.send("Page.getFrameTree")) as {
      frameTree: { frame: { id: string } };
    };
    await this.send("Page.setDocumentContent", {
      frameId: tree.frameTree.frame.id,
      html,
    });
    await this.evaluate(moduleScript);
  }

  async pressTab(shiftKey = false): Promise<void> {
    const modifiers = shiftKey ? 8 : 0;
    await this.send("Input.dispatchKeyEvent", {
      type: "rawKeyDown",
      key: "Tab",
      code: "Tab",
      windowsVirtualKeyCode: 9,
      nativeVirtualKeyCode: 9,
      modifiers,
    });
    await this.send("Input.dispatchKeyEvent", {
      type: "keyUp",
      key: "Tab",
      code: "Tab",
      windowsVirtualKeyCode: 9,
      nativeVirtualKeyCode: 9,
      modifiers,
    });
  }

  async evaluate<T>(expression: string): Promise<T> {
    const response = (await this.send("Runtime.evaluate", {
      expression,
      awaitPromise: true,
      returnByValue: true,
    })) as {
      result: { value?: T };
      exceptionDetails?: { text?: string; exception?: { description?: string } };
    };
    if (response.exceptionDetails) {
      throw new Error(
        response.exceptionDetails.exception?.description ??
          response.exceptionDetails.text ??
          "Runtime.evaluate failed",
      );
    }
    return response.result.value as T;
  }

  async close(): Promise<void> {
    this.terminalError ??= new Error("CDP session closed");
    for (const waiter of this.pending.values()) {
      waiter.reject(this.terminalError);
    }
    this.pending.clear();
    await this.closeProcess();
  }
}

function buildBrowserBundle(): string {
  const sourcePath = fileURLToPath(new URL("./modal-focus.ts", import.meta.url));
  const tsSource = readFileSync(sourcePath, "utf8");
  const jsSource = stripTypeScriptTypes(tsSource);
  const withoutExports = jsSource
    .replace(/^export\s+function\s+/gm, "function ")
    .replace(/^export\s+\{[^}]*\};?/gm, "");
  return `(() => {\n${withoutExports}\nwindow.__modalFocusTest = { modalFocus, isFocusableTarget, resolveFocusTarget };\n})();`;
}

const shouldSkipLocalBrowserSuite =
  !process.env.CHROME_BIN?.trim() &&
  process.env.CI !== "true" &&
  findChromeBinary() === null;

describe.skipIf(shouldSkipLocalBrowserSuite)(
  "modalFocus in real headless Chromium DOM",
  () => {
    let browser: CdpPipeSession;
    let bundleScript = "";

    beforeAll(async () => {
      const chromeBinary = resolveChromeBinary();
      bundleScript = buildBrowserBundle();
      browser = await CdpPipeSession.launch(chromeBinary);
    });

  afterAll(async () => {
    await browser?.close();
  });

  it("uses real layout client rects and keyboard Tab/Shift+Tab wrapping (including from body) while cleaning up listeners on destroy", async () => {
    await browser.setHtml(
      `<!doctype html>
      <html>
        <body style="overflow: clip">
          <button id="opener">Open modal</button>
          <button id="outside">Outside control</button>
          <div id="dialog" role="dialog" aria-modal="true">
            <button id="hidden-display" style="display: none">Display none</button>
            <button id="hidden-visibility" style="visibility: hidden">Visibility hidden</button>
            <button id="disabled-btn" disabled>Disabled</button>
            <button id="inert-btn" inert>Inert</button>
            <div aria-hidden="true"><button id="aria-hidden-btn">Aria hidden</button></div>
            <button id="close-btn" data-modal-initial-focus>Close</button>
            <button id="save-btn">Save</button>
          </div>
        </body>
      </html>`,
      bundleScript,
    );

    const mounted = await browser.evaluate<{
      activeId: string;
      overflow: string;
      tabIndex: string | null;
      displayNoneFocusable: boolean;
      visibilityHiddenFocusable: boolean;
    }>(`(() => {
      const opener = document.getElementById("opener");
      const dialog = document.getElementById("dialog");
      opener.focus();
      window.__handle = window.__modalFocusTest.modalFocus(dialog);
      return {
        activeId: document.activeElement?.id ?? "",
        overflow: document.body.style.overflow,
        tabIndex: dialog.getAttribute("tabindex"),
        displayNoneFocusable: window.__modalFocusTest.isFocusableTarget(document.getElementById("hidden-display")),
        visibilityHiddenFocusable: window.__modalFocusTest.isFocusableTarget(document.getElementById("hidden-visibility")),
      };
    })()`);

    expect(mounted.activeId).toBe("close-btn");
    expect(mounted.overflow).toBe("hidden");
    expect(mounted.tabIndex).toBe("-1");
    expect(mounted.displayNoneFocusable).toBe(false);
    expect(mounted.visibilityHiddenFocusable).toBe(false);

    // Real Shift+Tab from first tabbable wraps to last tabbable (skipping hidden/disabled/inert)
    await browser.pressTab(true);
    expect(await browser.evaluate<string>(`document.activeElement?.id ?? ""`)).toBe(
      "save-btn",
    );

    // Real Tab from last tabbable wraps back to first tabbable
    await browser.pressTab(false);
    expect(await browser.evaluate<string>(`document.activeElement?.id ?? ""`)).toBe(
      "close-btn",
    );

    // Real Tab advances naturally from close-btn to save-btn
    await browser.pressTab(false);
    expect(await browser.evaluate<string>(`document.activeElement?.id ?? ""`)).toBe(
      "save-btn",
    );

    // If activeElement drops to document.body (e.g. a focused button inside dialog was blurred),
    // document-level Tab and Shift+Tab wrap back into the dialog's first/last controls.
    await browser.evaluate(`document.activeElement?.blur()`);
    expect(await browser.evaluate<string>(`document.activeElement?.tagName ?? ""`)).toBe(
      "BODY",
    );
    await browser.pressTab(false);
    expect(await browser.evaluate<string>(`document.activeElement?.id ?? ""`)).toBe(
      "close-btn",
    );
    await browser.evaluate(`document.activeElement?.blur()`);
    await browser.pressTab(true);
    expect(await browser.evaluate<string>(`document.activeElement?.id ?? ""`)).toBe(
      "save-btn",
    );

    // Focusing an outside element while open pulls focus back into initial modal control
    const trappedId = await browser.evaluate<string>(`(() => {
      document.getElementById("outside").focus();
      return document.activeElement?.id ?? "";
    })()`);
    expect(trappedId).toBe("close-btn");

    // Destroying restores body overflow, restores opener, and detaches focusin/keydown traps
    const afterDestroy = await browser.evaluate<{
      restoredId: string;
      overflow: string;
      outsideFocusAfterDestroy: string;
    }>(`(() => {
      window.__handle.destroy();
      const restoredId = document.activeElement?.id ?? "";
      const overflow = document.body.style.overflow;
      document.getElementById("outside").focus();
      return {
        restoredId,
        overflow,
        outsideFocusAfterDestroy: document.activeElement?.id ?? "",
      };
    })()`);

    expect(afterDestroy.restoredId).toBe("opener");
    expect(afterDestroy.overflow).toBe("clip");
    expect(afterDestroy.outsideFocusAfterDestroy).toBe("outside");
  });

  it("restores options.fallback when opener is connected-but-unfocusable and restores connected opener when fallback is omitted or unmatched", async () => {
    await browser.setHtml(
      `<!doctype html>
      <html>
        <body>
          <article id="card-1"><button id="opener-1">Mark Read</button></article>
          <article id="card-2"><button id="next-card-btn">Shortlist next</button></article>
          <h2 id="empty-heading" tabindex="-1">All caught up</h2>
          <div id="dialog-1" role="dialog">
            <button id="dialog-close" data-modal-initial-focus>Close</button>
          </div>
          <div id="hidden-opener-wrap" style="display: none">
            <button id="zero-rect-opener">Zero rect opener</button>
          </div>
          <div id="dialog-2" role="dialog">
            <button id="dialog-2-close" data-modal-initial-focus>Close 2</button>
          </div>
          <div id="dialog-3" role="dialog">
            <button id="dialog-3-close" data-modal-initial-focus>Close 3</button>
          </div>
        </body>
      </html>`,
      bundleScript,
    );

    // 1. With options.fallback set (and updated via update()), connected-but-inert opener restores fallback
    const fallbackFocusedId = await browser.evaluate<string>(`(() => {
      const opener = document.getElementById("opener-1");
      const dialog = document.getElementById("dialog-1");
      opener.focus();
      const handle = window.__modalFocusTest.modalFocus(dialog, {
        fallback: "#missing-target",
      });
      handle.update({
        fallback: ["#next-card-btn", "#empty-heading"],
      });
      document.getElementById("card-1").inert = true;
      dialog.remove();
      handle.destroy();
      return document.activeElement?.id ?? "";
    })()`);
    expect(fallbackFocusedId).toBe("next-card-btn");

    // 2. Without options.fallback, connected HTMLElement opener with 0 client rects still has .focus() called
    const zeroRectFocusCalled = await browser.evaluate<boolean>(`(() => {
      const wrap = document.getElementById("hidden-opener-wrap");
      const opener = document.getElementById("zero-rect-opener");
      wrap.style.display = "block";
      opener.focus();
      const dialog2 = document.getElementById("dialog-2");
      const handle2 = window.__modalFocusTest.modalFocus(dialog2);
      wrap.style.display = "none";
      let focusCalls = 0;
      const origFocus = opener.focus.bind(opener);
      opener.focus = (opts) => {
        focusCalls += 1;
        origFocus(opts);
      };
      handle2.destroy();
      return focusCalls === 1;
    })()`);
    expect(zeroRectFocusCalled).toBe(true);

    // 3. With options.fallback set to an unmatched selector, connected zero-rect opener still receives .focus()
    const unmatchedFallbackFocusCalled = await browser.evaluate<boolean>(`(() => {
      const wrap = document.getElementById("hidden-opener-wrap");
      const opener = document.getElementById("zero-rect-opener");
      wrap.style.display = "block";
      opener.focus();
      const dialog3 = document.getElementById("dialog-3");
      const handle3 = window.__modalFocusTest.modalFocus(dialog3, {
        fallback: "#does-not-exist",
      });
      wrap.style.display = "none";
      let focusCalls = 0;
      const origFocus = opener.focus.bind(opener);
      opener.focus = (opts) => {
        focusCalls += 1;
        origFocus(opts);
      };
      handle3.destroy();
      return focusCalls === 1;
    })()`);
    expect(unmatchedFallbackFocusCalled).toBe(true);
  });

  it("reference-counts overlapping modals and releases scroll lock and focus trap immediately on native inert outro", async () => {
    await browser.setHtml(
      `<!doctype html>
      <html>
        <body style="overflow: auto">
          <button id="opener">Open</button>
          <button id="next-action">Next action</button>
          <div id="backdrop">
            <div id="dialog-a" role="dialog">
              <button id="a-close" data-modal-initial-focus>Close A</button>
            </div>
          </div>
          <div id="dialog-b" role="dialog">
            <button id="b-close" data-modal-initial-focus>Close B</button>
          </div>
        </body>
      </html>`,
      bundleScript,
    );

    const stackedResult = await browser.evaluate<{
      topActive: string;
      overflowWithBoth: string;
      overflowAfterFirstDestroy: string;
    }>(`(() => {
      const opener = document.getElementById("opener");
      opener.focus();
      window.__handleA = window.__modalFocusTest.modalFocus(
        document.getElementById("dialog-a"),
        { fallback: "#next-action" },
      );
      window.__handleB = window.__modalFocusTest.modalFocus(
        document.getElementById("dialog-b"),
      );
      const topActive = document.activeElement?.id ?? "";
      const overflowWithBoth = document.body.style.overflow;
      window.__handleB.destroy();
      window.__handleB.destroy();
      return {
        topActive,
        overflowWithBoth,
        overflowAfterFirstDestroy: document.body.style.overflow,
      };
    })()`);

    expect(stackedResult.topActive).toBe("b-close");
    expect(stackedResult.overflowWithBoth).toBe("hidden");
    expect(stackedResult.overflowAfterFirstDestroy).toBe("hidden");

    // Modal enters Svelte outro (dialog or backdrop becomes inert before destroy runs)
    const afterInertOutro = await browser.evaluate<
      Promise<{ activeId: string; overflow: string }>
    >(`(async () => {
      document.getElementById("opener").remove();
      document.getElementById("dialog-a").inert = true;
      await new Promise((resolve) => setTimeout(resolve, 20));
      const activeId = document.activeElement?.id ?? "";
      const overflow = document.body.style.overflow;
      window.__handleA.destroy();
      return { activeId, overflow };
    })()`);
    expect(afterInertOutro.activeId).toBe("next-action");
    expect(afterInertOutro.overflow).toBe("auto");
  });

  it("skips closed-details controls when resolving targets in Chromium", async () => {
    await browser.setHtml(
      `<!doctype html>
      <html><body>
        <details id="source-details">
          <summary id="source-summary">Edit source</summary>
          <form><button id="save-source-btn" type="submit">Save source</button></form>
        </details>
      </body></html>`,
      bundleScript,
    );

    const result = await browser.evaluate<{
      closedResolvedId: string;
      openResolvedId: string;
    }>(`(() => {
      const details = document.getElementById("source-details");
      const summary = document.getElementById("source-summary");
      const save = document.getElementById("save-source-btn");
      const closed = window.__modalFocusTest.resolveFocusTarget([save, summary]);
      details.open = true;
      const opened = window.__modalFocusTest.resolveFocusTarget([save, summary]);
      return {
        closedResolvedId: closed?.id ?? "",
        openResolvedId: opened?.id ?? "",
      };
    })()`);

    expect(result.closedResolvedId).toBe("source-summary");
    expect(result.openResolvedId).toBe("save-source-btn");
  });

  it("restores fallback focus after native <dialog> showModal() and close() when opener is detached or body, and respects restoreFocus: false", async () => {
    await browser.setHtml(
      `<!doctype html>
      <html>
        <body>
          <article id="card-a"><button id="mark-read-a">Mark Read A</button></article>
          <article id="card-b"><button id="save-b">Shortlist B</button></article>
          <h1 id="view-heading" tabindex="-1">Your shortlist.</h1>
          <dialog id="native-dialog">
            <button id="native-close" data-modal-initial-focus>Close</button>
          </dialog>
        </body>
      </html>`,
      bundleScript,
    );

    const result = await browser.evaluate<{
      afterDetachedCardClose: string;
      afterLastCardClose: string;
      afterRestoreDisabled: string;
    }>(`(() => {
      const dialog = document.getElementById("native-dialog");
      const openerA = document.getElementById("mark-read-a");
      openerA.focus();
      const capturedOpener = document.activeElement;
      dialog.showModal();
      // Native showModal already shifted document.activeElement inside dialog
      const handle1 = window.__modalFocusTest.modalFocus(dialog, {
        opener: capturedOpener,
        fallback: () => ["#save-b", "#view-heading"],
      });
      // Simulate optimistic Mark Read removing card-a
      document.getElementById("card-a").remove();
      dialog.close();
      handle1.destroy();
      const afterDetachedCardClose = document.activeElement?.id ?? document.activeElement?.tagName ?? "";

      // Now remove card-b while open and verify fallback lands on #view-heading (never BODY)
      const saveB = document.getElementById("save-b");
      saveB.focus();
      const capturedOpenerB = document.activeElement;
      dialog.showModal();
      const handle2 = window.__modalFocusTest.modalFocus(dialog, {
        opener: document.body,
        fallback: () => ["#save-b", "#view-heading"],
      });
      capturedOpenerB.closest("article").inert = true;
      dialog.close();
      handle2.destroy();
      const afterLastCardClose = document.activeElement?.id ?? document.activeElement?.tagName ?? "";

      // Verify restoreFocus: false leaves focus untouched
      dialog.showModal();
      const handle3 = window.__modalFocusTest.modalFocus(dialog, {
        opener: document.getElementById("view-heading"),
        fallback: "#view-heading",
        restoreFocus: false,
      });
      dialog.close();
      document.activeElement?.blur();
      handle3.destroy();
      const afterRestoreDisabled = document.activeElement?.id || document.activeElement?.tagName || "";

      return { afterDetachedCardClose, afterLastCardClose, afterRestoreDisabled };
    })()`);

    expect(result.afterDetachedCardClose).toBe("save-b");
    expect(result.afterLastCardClose).toBe("view-heading");
    expect(result.afterRestoreDisabled).toBe("BODY");
  });
});
