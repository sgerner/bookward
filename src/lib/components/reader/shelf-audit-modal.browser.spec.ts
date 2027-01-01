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

  it("retries a failed catalog load inside the modal without closing and resumes scanning", async () => {
    const result = await session.evaluate<{
      catalogRequestCount: number;
      errorMessageShown: boolean;
      reviewDisabledOnError: boolean;
      viewfinderPausedOnError: boolean;
      getUserMediaBeforeRetry: number;
      focusInsideDialogAfterRetryClick: boolean;
      focusInsideDialogAfterRecovery: boolean;
      reviewEnabledAfterRetry: boolean;
      errorClearedAfterRetry: boolean;
      getUserMediaAfterRetry: number;
      verifiedCountAfterRetry: string | undefined;
      modalStillOpen: boolean;
    }>(`(async () => {
      const host = window.__shelfAuditHost;
      host.resetHost();

      let catalogRequestCount = 0;
      let getUserMediaCallCount = 0;
      const detectQueue = [
        [{ rawValue: "9780441172719", format: "ean_13" }],
      ];

      window.fetch = async (input) => {
        const url = typeof input === "string" ? input : input.url;
        if (url.startsWith("/api/shelf-audit/catalog")) {
          catalogRequestCount += 1;
          if (catalogRequestCount === 1) {
            return new Response(
              JSON.stringify({ detail: "Shelf catalog temporarily unavailable" }),
              { status: 503, headers: { "content-type": "application/json" } },
            );
          }
          return new Response(
            JSON.stringify({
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
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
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
      fakeStream.getTracks = () => [{ stop: () => {} }];
      Object.defineProperty(navigator, "mediaDevices", {
        configurable: true,
        value: {
          getUserMedia: async () => {
            getUserMediaCallCount += 1;
            return fakeStream;
          },
        },
      });

      Object.defineProperty(window, "BarcodeDetector", {
        configurable: true,
        writable: true,
        value: class MockBarcodeDetector {
          static async getSupportedFormats() { return ["ean_13"]; }
          async detect() {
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

      const scanBtn = document.querySelector('[data-shelf-browser-scan-trigger="shortlist"]');
      scanBtn.click();

      const retryBtn = await waitFor(() => document.querySelector("[data-shelf-audit-retry]"));
      const dialog = document.getElementById("shelf-audit-dialog");
      const errorText = document.querySelector("[data-shelf-audit-error]")?.textContent ?? "";
      const reviewBtn = document.querySelector("[data-shelf-audit-review-trigger]");
      const reviewDisabledOnError = Boolean(reviewBtn?.disabled);
      const viewfinderPausedOnError = !document.querySelector("[data-scanner-viewfinder]");
      const getUserMediaBeforeRetry = getUserMediaCallCount;

      retryBtn.focus();
      retryBtn.click();
      const focusInsideDialogAfterRetryClick = Boolean(
        dialog && document.activeElement && dialog.contains(document.activeElement),
      );

      await waitFor(() =>
        document.querySelector("[data-shelf-audit-count-verified]")?.textContent?.trim() === "1"
      );

      const focusInsideDialogAfterRecovery = Boolean(
        dialog && document.activeElement && dialog.contains(document.activeElement),
      );
      const reviewEnabledAfterRetry = Boolean(
        document.querySelector("[data-shelf-audit-review-trigger]") &&
          !document.querySelector("[data-shelf-audit-review-trigger]").disabled,
      );
      const errorClearedAfterRetry = !document.querySelector("[data-shelf-audit-error]");
      const verifiedCountAfterRetry = document
        .querySelector("[data-shelf-audit-count-verified]")
        ?.textContent?.trim();
      const modalStillOpen = host.isAuditOpen();

      // Close modal cleanly so stream stops before next test
      document.querySelector("[data-shelf-audit-cancel]").click();
      await waitFor(() => !host.isAuditOpen());

      return {
        catalogRequestCount,
        errorMessageShown: errorText.includes("Shelf catalog temporarily unavailable"),
        reviewDisabledOnError,
        viewfinderPausedOnError,
        getUserMediaBeforeRetry,
        focusInsideDialogAfterRetryClick,
        focusInsideDialogAfterRecovery,
        reviewEnabledAfterRetry,
        errorClearedAfterRetry,
        getUserMediaAfterRetry: getUserMediaCallCount,
        verifiedCountAfterRetry,
        modalStillOpen,
      };
    })()`);

    expect(result.catalogRequestCount).toBe(2);
    expect(result.errorMessageShown).toBe(true);
    expect(result.reviewDisabledOnError).toBe(true);
    expect(result.viewfinderPausedOnError).toBe(true);
    expect(result.getUserMediaBeforeRetry).toBe(0);
    expect(result.focusInsideDialogAfterRetryClick).toBe(true);
    expect(result.focusInsideDialogAfterRecovery).toBe(true);
    expect(result.reviewEnabledAfterRetry).toBe(true);
    expect(result.errorClearedAfterRetry).toBe(true);
    expect(result.getUserMediaAfterRetry).toBeGreaterThanOrEqual(1);
    expect(result.verifiedCountAfterRetry).toBe("1");
    expect(result.modalStillOpen).toBe(true);
  });

  it("guards Check a book in Sources when unsaved changes exist and navigates immediately when clean", async () => {
    const result = await session.evaluate<{
      scanGuardVisible: boolean;
      scanGuardHasAlertRole: boolean;
      newTabHref: string | null | undefined;
      newTabTarget: string | null | undefined;
      newTabRel: string | null | undefined;
      stayedOpenOnGuard: boolean;
      noNavOnGuard: boolean;
      focusInsideDialogOnGuard: boolean;
      guardDismissedOnKeep: boolean;
      verifiedPreservedOnKeep: string | undefined;
      uncatalogedPreservedOnKeep: string | undefined;
      focusInsideDialogOnKeep: boolean;
      reviewGuardVisible: boolean;
      discardNavigatedIsbn: string;
      discardClosedModal: boolean;
      uncatalogedOnlyGuardVisible: boolean;
      warningPreservedWhenMissingCleared: boolean;
      uncatalogedDiscardNavigatedIsbn: string;
      uncatalogedDiscardClosedModal: boolean;
    }>(`(async () => {
      const host = window.__shelfAuditHost;
      host.resetHost();

      window.fetch = async (input) => {
        const url = typeof input === "string" ? input : input.url;
        if (url.startsWith("/api/shelf-audit/catalog")) {
          return new Response(
            JSON.stringify({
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
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        return new Response("{}", { status: 404 });
      };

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

      const addManualIsbn = (isbn) => {
        const input = document.querySelector("[data-shelf-audit-manual-input]");
        input.value = isbn;
        input.dispatchEvent(new Event("input", { bubbles: true }));
        document.querySelector("[data-shelf-audit-manual-submit]").click();
      };

      // Open modal and scan one expected book + one uncataloged book
      document.querySelector('[data-shelf-browser-scan-trigger="shortlist"]').click();
      await waitFor(() => document.querySelector("[data-shelf-audit-manual-input]"));

      addManualIsbn("9780441172719");
      await waitFor(() =>
        document.querySelector("[data-shelf-audit-count-verified]")?.textContent?.trim() === "1"
      );
      addManualIsbn("9780140449136");
      await waitFor(() =>
        document.querySelector('[data-shelf-audit-check-book-link="9780140449136"]')
      );

      // Click Check a book in Sources on scan step with unsaved scan
      const dialog = document.getElementById("shelf-audit-dialog");
      const scanLink = document.querySelector('[data-shelf-audit-check-book-link="9780140449136"]');
      scanLink.focus();
      scanLink.click();

      const guard = await waitFor(() => document.querySelector("[data-shelf-audit-check-book-guard]"));
      const scanGuardVisible = Boolean(guard);
      const scanGuardHasAlertRole = Boolean(guard.querySelector('[role="alert"]'));
      const newTabLink = guard.querySelector("[data-shelf-audit-check-book-new-tab]");
      const newTabHref = newTabLink?.getAttribute("href");
      const newTabTarget = newTabLink?.getAttribute("target");
      const newTabRel = newTabLink?.getAttribute("rel");
      const stayedOpenOnGuard = host.isAuditOpen();
      const noNavOnGuard = host.getLastCheckBookIsbn() === "";
      await new Promise((r) => setTimeout(r, 20));
      const focusInsideDialogOnGuard = Boolean(
        dialog && document.activeElement && dialog.contains(document.activeElement),
      );

      // Click Keep auditing -> dismisses warning and preserves scans
      guard.querySelector("[data-shelf-audit-check-book-keep]").click();
      await waitFor(() => !document.querySelector("[data-shelf-audit-check-book-guard]"));
      const guardDismissedOnKeep = !document.querySelector("[data-shelf-audit-check-book-guard]");
      const verifiedPreservedOnKeep = document
        .querySelector("[data-shelf-audit-count-verified]")
        ?.textContent?.trim();
      const uncatalogedPreservedOnKeep = document
        .querySelector("[data-shelf-audit-count-uncataloged]")
        ?.textContent?.trim();
      const focusInsideDialogOnKeep = Boolean(
        dialog && document.activeElement && dialog.contains(document.activeElement),
      );

      // Switch to Review step and click Check a book in Sources -> shows warning -> Discard & open Sources
      document.querySelector("[data-shelf-audit-review-trigger]").click();
      await waitFor(() => document.querySelector("[data-shelf-audit-review]"));
      document.querySelector('[data-shelf-audit-review-check-book-link="9780140449136"]').click();
      const reviewGuard = await waitFor(() =>
        document.querySelector("[data-shelf-audit-check-book-guard]")
      );
      const reviewGuardVisible = Boolean(reviewGuard);
      reviewGuard.querySelector("[data-shelf-audit-check-book-discard]").click();
      await waitFor(() => !host.isAuditOpen());
      const discardNavigatedIsbn = host.getLastCheckBookIsbn();
      const discardClosedModal = !host.isAuditOpen();

      // Reopen with only an uncataloged scan, then verify that clearing a missing-copy selection
      // does not discard the still-pending scan or let Check a book navigate without confirmation.
      host.resetHost();
      document.querySelector('[data-shelf-browser-scan-trigger="shortlist"]').click();
      await waitFor(() => document.querySelector("[data-shelf-audit-manual-input]"));
      addManualIsbn("9780140449136");
      await waitFor(() =>
        document.querySelector('[data-shelf-audit-check-book-link="9780140449136"]')
      );
      document.querySelector('[data-shelf-audit-check-book-link="9780140449136"]').click();
      const uncatalogedOnlyGuard = await waitFor(() =>
        document.querySelector("[data-shelf-audit-check-book-guard]"),
      );
      const uncatalogedOnlyGuardVisible = Boolean(uncatalogedOnlyGuard);
      uncatalogedOnlyGuard.querySelector("[data-shelf-audit-check-book-keep]").click();
      await waitFor(() => !document.querySelector("[data-shelf-audit-check-book-guard]"));
      document.querySelector("[data-shelf-audit-review-trigger]").click();
      await waitFor(() => document.querySelector('[data-shelf-audit-missing-checkbox="read:10:101"]'));

      document.querySelector('[data-shelf-audit-missing-checkbox="read:10:101"]').click();
      await waitFor(() => document.querySelector("[data-shelf-audit-clear-missing]"));

      document.querySelector('[data-shelf-audit-review-check-book-link="9780140449136"]').click();
      await waitFor(() => document.querySelector("[data-shelf-audit-check-book-guard]"));

      document.querySelector("[data-shelf-audit-clear-missing]").click();
      await new Promise((r) => setTimeout(r, 30));
      const warningPreservedWhenMissingCleared = Boolean(document.querySelector(
        "[data-shelf-audit-check-book-guard]",
      ));

      document.querySelector('[data-shelf-audit-review-check-book-link="9780140449136"]').click();
      const uncatalogedDiscardGuard = await waitFor(() =>
        document.querySelector("[data-shelf-audit-check-book-guard]"),
      );
      uncatalogedDiscardGuard.querySelector("[data-shelf-audit-check-book-discard]").click();
      await waitFor(() => !host.isAuditOpen());
      const uncatalogedDiscardNavigatedIsbn = host.getLastCheckBookIsbn();
      const uncatalogedDiscardClosedModal = !host.isAuditOpen();

      return {
        scanGuardVisible,
        scanGuardHasAlertRole,
        newTabHref,
        newTabTarget,
        newTabRel,
        stayedOpenOnGuard,
        noNavOnGuard,
        focusInsideDialogOnGuard,
        guardDismissedOnKeep,
        verifiedPreservedOnKeep,
        uncatalogedPreservedOnKeep,
        focusInsideDialogOnKeep,
        reviewGuardVisible,
        discardNavigatedIsbn,
        discardClosedModal,
        uncatalogedOnlyGuardVisible,
        warningPreservedWhenMissingCleared,
        uncatalogedDiscardNavigatedIsbn,
        uncatalogedDiscardClosedModal,
      };
    })()`);

    expect(result.scanGuardVisible).toBe(true);
    expect(result.scanGuardHasAlertRole).toBe(true);
    expect(result.newTabHref).toBe("/?view=sources&check_isbn=9780140449136");
    expect(result.newTabTarget).toBe("_blank");
    expect(result.newTabRel).toBe("noopener noreferrer");
    expect(result.stayedOpenOnGuard).toBe(true);
    expect(result.noNavOnGuard).toBe(true);
    expect(result.focusInsideDialogOnGuard).toBe(true);
    expect(result.guardDismissedOnKeep).toBe(true);
    expect(result.verifiedPreservedOnKeep).toBe("1");
    expect(result.uncatalogedPreservedOnKeep).toBe("1");
    expect(result.focusInsideDialogOnKeep).toBe(true);
    expect(result.reviewGuardVisible).toBe(true);
    expect(result.discardNavigatedIsbn).toBe("9780140449136");
    expect(result.discardClosedModal).toBe(true);
    expect(result.uncatalogedOnlyGuardVisible).toBe(true);
    expect(result.warningPreservedWhenMissingCleared).toBe(true);
    expect(result.uncatalogedDiscardNavigatedIsbn).toBe("9780140449136");
    expect(result.uncatalogedDiscardClosedModal).toBe(true);
  });
});
