import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../svelte-dom-test-harness";

describe("ShelfAuditModal continuous scan-to-verify workflow in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile:
        "src/lib/components/reader/__virtual_shelf_audit_browser_entry.ts",
      includeTailwindAndLayoutCss: true,
      files: {
        "src/lib/components/reader/__virtual_ShelfAuditHost.svelte": `
          <script lang="ts">
            import ShelfPathBrowser from "./ShelfPathBrowser.svelte";
            import ShelfAuditModal from "./ShelfAuditModal.svelte";
            import type { ShelfAuditReconcileResult } from "#lib/shelf-audit.js";

            let activePath = $state("Living Room > Bookcase A > Shelf 1");
            let activeMode = $state<"substring" | "branch">("branch");
            let auditOpen = $state(false);
            let auditPath = $state("");
            let auditOpener = $state<HTMLElement | null>(null);
            let lastReconciled = $state<ShelfAuditReconcileResult | null>(null);
            let lastCheckBookIsbn = $state("");

            const shelfLocations = [
              "Living Room > Bookcase A > Shelf 1",
              "Living Room > Bookcase A > Shelf 1",
              "Study > Top Shelf",
            ];

            function handleScanShelf(branchPath: string, opener: HTMLElement | null) {
              auditPath = branchPath;
              auditOpener = opener;
              auditOpen = true;
            }

            (window as unknown as Record<string, unknown>).__shelfAuditHost = {
              getLastReconciled: () =>
                lastReconciled ? { ...lastReconciled } : null,
              getLastCheckBookIsbn: () => lastCheckBookIsbn,
              isAuditOpen: () => auditOpen,
              resetHost: () => {
                auditOpen = false;
                auditPath = "";
                auditOpener = null;
                lastReconciled = null;
                lastCheckBookIsbn = "";
                activePath = "Living Room > Bookcase A > Shelf 1";
                activeMode = "branch";
              },
            };
          </script>

          <main class="mx-auto max-w-4xl p-6">
            <ShelfPathBrowser
              scope="shortlist"
              {shelfLocations}
              {activePath}
              {activeMode}
              onSelectPath={(path, mode) => {
                activePath = path;
                activeMode = mode;
              }}
              onScanShelf={handleScanShelf}
            />

            {#if auditOpen}
              <ShelfAuditModal
                open={auditOpen}
                shelfPath={auditPath}
                opener={auditOpener}
                cooldownMs={3000}
                onClose={() => {
                  auditOpen = false;
                }}
                onReconciled={(result) => {
                  lastReconciled = result;
                }}
                onOpenCheckBook={(isbn) => {
                  lastCheckBookIsbn = isbn;
                  auditOpen = false;
                }}
              />
            {/if}
          </main>
        `,
        "src/lib/components/reader/__virtual_shelf_audit_browser_entry.ts": `
          import { mount } from "svelte";
          import Host from "./__virtual_ShelfAuditHost.svelte";

          document.documentElement.dataset.theme = "cerberus";
          document.documentElement.dataset.mode = "light";
          const target = document.getElementById("app")!;
          mount(Host, { target });
        `,
      },
    });

    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.loadBundle(bundle);
  });

  afterAll(async () => {
    await session?.close();
  });

  it("scans continuously, ignores duplicate frames, flags misplaced and uncataloged books, and reconciles atomically", async () => {
    const result = await session.evaluate<{
      detectCallCount: number;
      stoppedBeforeReview: number;
      stoppedAtReview: number;
      verifiedCount: string | undefined;
      remainingCount: string | undefined;
      misplacedHasRecordedShelf: boolean;
      checkBookHref: string | null | undefined;
      reconcileCalls: Array<{
        shelf_path: string;
        verified_at: string;
        items: Array<{
          target_type: string;
          target_id: number;
          copy_id: number | null;
          inventory_status: string;
          move_to_shelf: boolean;
        }>;
      }>;
      lastReconciled: { total_updated: number } | null;
    }>(`(async () => {
      const host = window.__shelfAuditHost;
      host.resetHost();

      const reconcileCalls = [];
      let stoppedTracks = 0;
      let detectCallCount = 0;
      const detectQueue = [
        [{ rawValue: "9780441172719", format: "ean_13" }], // Dune (matched)
        [{ rawValue: "9780441172719", format: "ean_13" }], // immediate duplicate frame -> ignored by cooldown
        [{ rawValue: "9780441478125", format: "ean_13" }], // Left Hand (misplaced from Study > Top Shelf)
        [{ rawValue: "9780140449136", format: "ean_13" }], // Uncataloged
      ];

      window.fetch = async (input, init) => {
        const url = typeof input === "string" ? input : input.url;
        if (url.startsWith("/api/shelf-audit/catalog")) {
          return new Response(JSON.stringify({
            shelf_path: "Living Room > Bookcase A > Shelf 1",
            expected_copies: [
              {
                target_type: "read",
                target_id: 10,
                copy_id: 101,
                is_primary: true,
                title: "Dune",
                author: "Frank Herbert",
                isbn13: "9780441172719",
                isbns: ["9780441172719"],
                shelf_location: "Living Room > Bookcase A > Shelf 1",
                inventory_status: null,
                last_verified_at: null,
                book_format: "paperback",
                copy_condition: "good",
              },
              {
                target_type: "candidate",
                target_id: 20,
                copy_id: 201,
                is_primary: true,
                title: "Hyperion",
                author: "Dan Simmons",
                isbn13: "9780553283686",
                isbns: ["9780553283686"],
                shelf_location: "Living Room > Bookcase A > Shelf 1",
                inventory_status: null,
                last_verified_at: null,
                book_format: "hardcover",
                copy_condition: "fine",
              },
            ],
            other_copies: [
              {
                target_type: "read",
                target_id: 30,
                copy_id: 301,
                is_primary: true,
                title: "The Left Hand of Darkness",
                author: "Ursula K. Le Guin",
                isbn13: "9780441478125",
                isbns: ["9780441478125"],
                shelf_location: "Study > Top Shelf",
                inventory_status: null,
                last_verified_at: null,
                book_format: "paperback",
                copy_condition: "good",
              },
            ],
          }), { status: 200, headers: { "content-type": "application/json" } });
        }
        if (url === "/api/shelf-audit/reconcile") {
          const parsed = JSON.parse(String(init?.body ?? "{}"));
          reconcileCalls.push(parsed);
          return new Response(JSON.stringify({
            shelf_path: parsed.shelf_path,
            verified_at: parsed.verified_at,
            verified_count: 2,
            moved_count: 1,
            missing_count: 1,
            total_updated: 3,
            updated_reads: [],
            updated_candidates: [],
          }), { status: 200, headers: { "content-type": "application/json" } });
        }
        return new Response("{}", { status: 404 });
      };

      Object.defineProperty(window, "isSecureContext", {
        configurable: true,
        value: true,
      });
      Object.defineProperty(HTMLMediaElement.prototype, "readyState", {
        configurable: true,
        get: () => 4,
      });
      HTMLMediaElement.prototype.play = async () => {};
      HTMLMediaElement.prototype.pause = () => {};

      const fakeStream = new MediaStream();
      fakeStream.getTracks = () => [{ stop: () => { stoppedTracks += 1; } }];
      Object.defineProperty(navigator, "mediaDevices", {
        configurable: true,
        value: { getUserMedia: async () => fakeStream },
      });

      Object.defineProperty(window, "BarcodeDetector", {
        configurable: true,
        writable: true,
        value: class MockBarcodeDetector {
          static async getSupportedFormats() { return ["ean_13"]; }
          async detect() {
            detectCallCount += 1;
            return detectQueue.shift() ?? [];
          }
        },
      });

      const waitFor = async (fn, timeoutMs = 4000) => {
        const start = Date.now();
        while (Date.now() - start < timeoutMs) {
          const value = fn();
          if (value) return value;
          await new Promise((r) => setTimeout(r, 30));
        }
        throw new Error("Timed out waiting for condition");
      };

      // 1. Click Scan shelf button in ShelfPathBrowser
      const scanBtn = document.querySelector('[data-shelf-browser-scan-trigger="shortlist"]');
      if (!scanBtn) throw new Error("Scan shelf button not found");
      scanBtn.click();

      // 2. Wait until all 3 unique scans have been processed in continuous mode
      await waitFor(() => {
        const v = document.querySelector("[data-shelf-audit-count-verified]")?.textContent?.trim();
        const m = document.querySelector("[data-shelf-audit-count-misplaced]")?.textContent?.trim();
        const u = document.querySelector("[data-shelf-audit-count-uncataloged]")?.textContent?.trim();
        return v === "1" && m === "1" && u === "1";
      });

      // Camera should still be open (not stopped after detections)
      const stoppedBeforeReview = stoppedTracks;
      const verifiedCount = document.querySelector("[data-shelf-audit-count-verified]")?.textContent?.trim();
      const remainingCount = document.querySelector("[data-shelf-audit-count-remaining]")?.textContent?.trim();
      const misplacedText = document.querySelector('[data-shelf-audit-misplaced-item="9780441478125"]')?.textContent ?? "";
      const checkBookHref = document.querySelector('[data-shelf-audit-check-book-link="9780140449136"]')?.getAttribute("href");

      // Toggle move to shelf on the misplaced copy
      const moveToggle = document.querySelector('[data-shelf-audit-move-toggle="9780441478125"]');
      moveToggle.click();

      // 3. Open Review & save step (pauses camera)
      document.querySelector("[data-shelf-audit-review-trigger]").click();
      await waitFor(() => document.querySelector("[data-shelf-audit-review]"));
      const stoppedAtReview = stoppedTracks;

      // Mark unscanned Hyperion as missing
      const missingCheckbox = document.querySelector('[data-shelf-audit-missing-checkbox="candidate:20:201"]');
      if (!missingCheckbox) throw new Error("Missing checkbox for Hyperion not found");
      missingCheckbox.click();

      // Submit atomic reconciliation
      document.querySelector("[data-shelf-audit-save]").click();
      await waitFor(() => !host.isAuditOpen());

      return {
        detectCallCount,
        stoppedBeforeReview,
        stoppedAtReview,
        verifiedCount,
        remainingCount,
        misplacedHasRecordedShelf: misplacedText.includes("Study > Top Shelf"),
        checkBookHref,
        reconcileCalls,
        lastReconciled: host.getLastReconciled(),
      };
    })()`);

    expect(result.detectCallCount).toBeGreaterThanOrEqual(4);
    expect(result.stoppedBeforeReview).toBe(0);
    expect(result.stoppedAtReview).toBeGreaterThanOrEqual(1);
    expect(result.verifiedCount).toBe("1");
    expect(result.remainingCount).toBe("1");
    expect(result.misplacedHasRecordedShelf).toBe(true);
    expect(result.checkBookHref).toBe("/?view=sources&check_isbn=9780140449136");
    expect(result.reconcileCalls).toHaveLength(1);
    expect(result.reconcileCalls[0].items).toEqual([
      {
        target_type: "read",
        target_id: 10,
        copy_id: 101,
        inventory_status: "present",
        move_to_shelf: false,
      },
      {
        target_type: "read",
        target_id: 30,
        copy_id: 301,
        inventory_status: "present",
        move_to_shelf: true,
      },
      {
        target_type: "candidate",
        target_id: 20,
        copy_id: 201,
        inventory_status: "missing",
        move_to_shelf: false,
      },
    ]);
    expect(result.lastReconciled?.total_updated).toBe(3);
  });

  it("supports manual ISBN fallback when camera is unavailable and restores focus without saving on cancel", async () => {
    const result = await session.evaluate<{
      reconcileCallCount: number;
      stoppedTracks: number;
      focusRestoredToTrigger: boolean;
    }>(`(async () => {
      const host = window.__shelfAuditHost;
      host.resetHost();

      let reconcileCallCount = 0;
      let stoppedTracks = 0;

      window.fetch = async (input) => {
        const url = typeof input === "string" ? input : input.url;
        if (url.startsWith("/api/shelf-audit/catalog")) {
          return new Response(JSON.stringify({
            shelf_path: "Living Room > Bookcase A > Shelf 1",
            expected_copies: [
              {
                target_type: "read",
                target_id: 10,
                copy_id: 101,
                is_primary: true,
                title: "Dune",
                author: "Frank Herbert",
                isbn13: "9780441172719",
                isbns: ["9780441172719"],
                shelf_location: "Living Room > Bookcase A > Shelf 1",
                inventory_status: null,
                last_verified_at: null,
                book_format: "paperback",
                copy_condition: "good",
              },
            ],
            other_copies: [],
          }), { status: 200, headers: { "content-type": "application/json" } });
        }
        if (url === "/api/shelf-audit/reconcile") {
          reconcileCallCount += 1;
        }
        return new Response("{}", { status: 404 });
      };

      // Simulate unsupported browser (no BarcodeDetector)
      delete window.BarcodeDetector;

      const waitFor = async (fn, timeoutMs = 4000) => {
        const start = Date.now();
        while (Date.now() - start < timeoutMs) {
          const value = fn();
          if (value) return value;
          await new Promise((r) => setTimeout(r, 30));
        }
        throw new Error("Timed out waiting for condition");
      };

      const scanBtn = document.querySelector('[data-shelf-browser-scan-trigger="shortlist"]');
      scanBtn.focus();
      scanBtn.click();

      await waitFor(() => document.querySelector("[data-shelf-audit-manual-input]"));

      // Enter ISBN manually
      const manualInput = document.querySelector("[data-shelf-audit-manual-input]");
      manualInput.value = "9780441172719";
      manualInput.dispatchEvent(new Event("input", { bubbles: true }));
      document.querySelector("[data-shelf-audit-manual-submit]").click();

      await waitFor(() =>
        document.querySelector("[data-shelf-audit-count-verified]")?.textContent?.trim() === "1"
      );

      // Cancel modal
      document.querySelector("[data-shelf-audit-cancel]").click();
      await waitFor(() => !host.isAuditOpen());
      await new Promise((r) => setTimeout(r, 60));

      return {
        reconcileCallCount,
        stoppedTracks,
        focusRestoredToTrigger: document.activeElement === scanBtn,
      };
    })()`);

    expect(result.reconcileCallCount).toBe(0);
    expect(result.focusRestoredToTrigger).toBe(true);
  });
});
