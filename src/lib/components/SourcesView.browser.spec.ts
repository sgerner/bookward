import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "./svelte-dom-test-harness";

describe("SourcesView triage layout, counts, and focus recovery in Chromium", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/lib/components/__sources_triage_browser_entry.ts",
      includeTailwindAndLayoutCss: true,
      files: {
        "src/lib/components/__SourcesTriageHarness.svelte": `
          <script lang="ts">
            import { tick } from "svelte";
            import SourcesView from "#lib/components/reader/SourcesView.svelte";
            import {
              reconcilePendingFocusAfterUpdate,
              resolvePendingActionFallback,
            } from "#lib/pending-focus.js";
            import type {
              FormState,
              PageProfile,
              PageSource,
              ReaderPageData,
            } from "#lib/components/reader/types.js";

            const profile: PageProfile = {
              goodreads_url: "",
              goodreads_rss_last_sync_at: "",
              goodreads_rss_last_status: "",
              goodreads_rss_last_attempt_at: "",
              goodreads_rss_last_error: "",
              default_source_enabled: 1,
              default_source_id: 1,
              librar_url: "",
              librar_connected: 0,
              embedding_backend: "local",
              embedding_model: "local-hash-v1",
              embedding_url: "",
              embedding_api_key_set: false,
              nyt_api_key_set: false,
              librarr_url: "",
              librarr_api_key_set: false,
              librarr_media_type: "ebook",
              source_sync_interval_hours: 24,
              digest: {
                enabled: false,
                channels: [],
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
              llm_rerank: {
                enabled: false,
                mode: "",
                provider: "",
                api_url: "",
                api_key_set: false,
                model: "",
                last_status: "",
                last_error: "",
                last_attempt_at: "",
                last_success_at: "",
                cooldown_until: "",
              },
              api_tokens: [],
              unreadable_secrets: [],
            };

            let sources = $state<PageSource[]>([
              {
                id: 17,
                name: "Speculative Weekly",
                label: "Speculative Weekly",
                url: "https://speculative.example/rss.xml",
                enabled: 1,
                kind: "web",
                is_default: 0,
                is_custom: true,
                lifecycle: "permanent",
                filters: { include_genres: [], exclude_genres: [] },
                last_status: "error:Timeout",
                last_scanned_at: null,
                last_attempted_at: "2026-10-12T10:00:00Z",
              },
              {
                id: 18,
                name: "Healthy Indie",
                label: "Healthy Indie",
                url: "https://indie.example/feed.xml",
                enabled: 1,
                kind: "web",
                is_default: 0,
                is_custom: true,
                lifecycle: "permanent",
                filters: { include_genres: [], exclude_genres: [] },
                last_status: "ok:12",
                last_scanned_at: "2026-10-12T10:00:00Z",
                last_attempted_at: "2026-10-12T10:00:00Z",
              },
              {
                id: 19,
                name: "Paused Archive",
                label: "Paused Archive",
                url: "https://paused.example/atom.xml",
                enabled: 0,
                kind: "web",
                is_default: 0,
                is_custom: true,
                lifecycle: "permanent",
                filters: { include_genres: [], exclude_genres: [] },
                last_status: "ok:4",
                last_scanned_at: "2026-10-01T10:00:00Z",
                last_attempted_at: "2026-10-01T10:00:00Z",
              },
            ]);

            let defaultSourceEnabled = $state(true);
            let formState = $state<FormState>(null);
            (window as any).__setSourceResult = (data: FormState) => { formState = data; };
            let pending = $state(new Set<string>());

            function withPending(key: string, add: boolean) {
              const next = new Set(pending);
              if (add) next.add(key);
              else next.delete(key);
              pending = next;
            }

            function isPending(key: string) {
              return pending.has(key);
            }

            const activeSourceCount = $derived(
              sources.filter((s) => s.enabled === 1).length +
                (defaultSourceEnabled ? 1 : 0),
            );

            const data = $derived({
              user: {
                user_id: "user-1",
                profile_id: "profile-1",
                username: "reader",
                display_name: "Reader",
                role: "admin",
              },
              books: [],
              decisions: [],
              history: [],
              readCount: 4,
              sources,
              profile,
            } as unknown as ReaderPageData);

            function setPending(key: string) {
              return ({ formElement, submitter }: { formElement: HTMLFormElement; submitter: HTMLElement | null }) => {
                const doc = formElement?.ownerDocument ?? document;
                const hadFocus = Boolean(submitter && doc.activeElement === submitter);
                withPending(key, true);
                return async ({ update }: { update: (opts?: unknown) => Promise<void> }) => {
                  await update({ reset: false, navigate: false, invalidateAll: false });
                  if (key === "toggle-default") {
                    defaultSourceEnabled = !defaultSourceEnabled;
                  } else if (key.startsWith("toggle-source-")) {
                    const id = Number(key.slice("toggle-source-".length));
                    sources = sources.map((s) =>
                      s.id === id ? { ...s, enabled: s.enabled ? 0 : 1 } : s,
                    );
                  }
                  withPending(key, false);
                  if (hadFocus) {
                    await tick();
                    reconcilePendingFocusAfterUpdate({
                      doc,
                      submitter,
                      hadFocus,
                      fallback: resolvePendingActionFallback(key, formElement),
                    });
                  }
                };
              };
            }

            function handleSourceEditSuccess(_data: unknown, sourceId?: number) {
              if (sourceId == null) return;
              // Mirror backend update_source clearing last_status on URL/name update
              sources = sources.map((s) =>
                s.id === sourceId
                  ? { ...s, label: "Fixed Feed", last_status: null }
                  : s,
              );
            }

            (window as unknown as {
              __mockFormAction: (input: { action: URL }) => Promise<{ result: Record<string, unknown> }>;
            }).__mockFormAction = async () => ({
              result: { type: "success", status: 200, data: { message: "Updated." } },
            });
          </script>

          <main class="mx-auto max-w-6xl p-6">
            <SourcesView
              {data}
              {sources}
              {profile}
              {formState}
              activeView="sources"
              {defaultSourceEnabled}
              {activeSourceCount}
              sourceEnabled={(source) => Boolean(source.enabled)}
              optimisticDefaultToggle={() => ({ commit: () => {}, rollback: () => {} })}
              optimisticSourceToggle={() => ({ commit: () => {}, rollback: () => {} })}
              {setPending}
              {withPending}
              {isPending}
              announceActionError={() => {}}
              onSourceEditSuccess={handleSourceEditSuccess}
              motionDuration={() => 0}
              motionDelay={() => 0}
            />
          </main>
        `,
        "src/lib/components/__sources_triage_browser_entry.ts": `
          import "../../routes/layout.css";
          import { mount } from "svelte";
          import Harness from "./__SourcesTriageHarness.svelte";

          mount(Harness, {
            target: document.getElementById("app")!,
          });
        `,
      },
    });

    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.loadBundle(bundle);
  });

  afterAll(async () => {
    await session?.close();
  });

  it("aligns Permanent count with All chip, keeps tablist fixed on Import, and recovers focus across clear, toggle, and edit actions", async () => {
    const result = await session.evaluate<{
      allChipCount: string;
      tabTopPermanent: number;
      tabTopImport: number;
      tabTopReturn: number;
      activeAfterClearSearch: string;
      activeAfterClearFilters: string;
      activeAfterToggleSourceWithRemaining: string;
      activeAfterToggleDefaultToEmpty: string;
      activeAfterDetachedEdit: string;
    }>(`
      (async () => {
        const wait = (ms = 40) => new Promise((r) => setTimeout(r, ms));
        await wait(60);

        const permanentTab = document.getElementById("sources-panel-tab-permanent");
        const importTab = document.getElementById("sources-panel-tab-import");
        const tablist = document.querySelector('[aria-label="Sources sections"]');
        const chipButtons = () =>
          Array.from(
            document.querySelectorAll('[aria-label="Filter sources by status"] button'),
          );
        const clickChip = (label) => {
          const btn = chipButtons().find((b) => (b.textContent ?? "").includes(label));
          btn?.click();
        };
        const allChip = chipButtons().find((b) => (b.textContent ?? "").includes("All"));
        const allChipCount = (allChip?.querySelectorAll("span")[1]?.textContent ?? "").trim();

        // 1. Zero tab shift when switching Permanent -> Import -> Permanent
        const tabTopPermanent = Math.round(tablist.getBoundingClientRect().top);
        importTab.click();
        await wait(50);
        const tabTopImport = Math.round(tablist.getBoundingClientRect().top);
        permanentTab.click();
        await wait(50);
        const tabTopReturn = Math.round(tablist.getBoundingClientRect().top);

        // 2. Clear source search moves focus to #sources-search-input
        const searchInput = document.getElementById("sources-search-input");
        searchInput.value = "no-match-xyz";
        searchInput.dispatchEvent(new Event("input", { bubbles: true }));
        await wait(40);
        const clearSearchBtn = document.querySelector('[aria-label="Clear source search"]');
        clearSearchBtn.focus();
        clearSearchBtn.click();
        await wait(40);
        const activeAfterClearSearch = document.activeElement?.id ?? document.activeElement?.tagName ?? "";

        // 3. Empty-state [data-clear-source-filters] moves focus to #sources-search-input
        searchInput.value = "no-match-xyz";
        searchInput.dispatchEvent(new Event("input", { bubbles: true }));
        await wait(40);
        const clearFiltersBtn = document.querySelector("[data-clear-source-filters]");
        clearFiltersBtn.focus();
        clearFiltersBtn.click();
        await wait(40);
        const activeAfterClearFilters = document.activeElement?.id ?? document.activeElement?.tagName ?? "";

        // 4. Filtered toggle-source-* with remaining visible switch focuses a remaining switch
        clickChip("Paused");
        await wait(40);
        // Paused Archive (id 19) is the only paused source -> toggle it so 0 paused remain
        const pausedSwitch = document.getElementById("toggle-source-switch-19");
        pausedSwitch.focus();
        pausedSwitch.click();
        await wait(60);
        // Wait: 0 paused remain -> focuses [data-clear-source-filters]
        const activeAfterPauseToEmpty =
          document.activeElement?.hasAttribute("data-clear-source-filters")
            ? "clear-filters"
            : document.activeElement?.id || document.activeElement?.tagName || "";

        // Now go to Active chip (all 4 sources are active: 17, 18, 19, default)
        clickChip("Active");
        await wait(40);
        const source18Switch = document.getElementById("toggle-source-switch-18");
        source18Switch.focus();
        source18Switch.click();
        await wait(60);
        const activeAfterToggleSourceWithRemaining =
          document.activeElement?.getAttribute("role") === "switch"
            ? "switch:" + document.activeElement.id
            : document.activeElement?.id || document.activeElement?.tagName || "";

        // 5. Filtered toggle-default when searching "demo" leaves 0 matching active sources -> focuses [data-clear-source-filters]
        searchInput.value = "demo";
        searchInput.dispatchEvent(new Event("input", { bubbles: true }));
        await wait(40);
        const defaultSwitch = document.getElementById("toggle-default-source-switch");
        defaultSwitch.focus();
        defaultSwitch.click();
        await wait(60);
        const activeAfterToggleDefaultToEmpty =
          document.activeElement?.hasAttribute("data-clear-source-filters")
            ? "clear-filters"
            : document.activeElement?.id || document.activeElement?.tagName || "";

        // Reset filters and test detached edit under "Needs attention" (id 17 has error:Timeout)
        document.querySelector("[data-clear-source-filters]")?.click();
        await wait(40);
        clickChip("Needs attention");
        await wait(40);
        const editSummary = document.getElementById("edit-source-summary-17");
        editSummary.click();
        await wait(40);
        const editForm = editSummary.closest("details").querySelector("form");
        const saveBtn = editForm.querySelector('button[type="submit"]');
        saveBtn.focus();
        saveBtn.click();
        await wait(80);
        const activeAfterDetachedEdit =
          document.activeElement?.hasAttribute("data-clear-source-filters")
            ? "clear-filters"
            : document.activeElement?.id || document.activeElement?.tagName || "";

        // Sanity check that activeAfterPauseToEmpty also stayed off BODY
        if (activeAfterPauseToEmpty !== "clear-filters") {
          throw new Error("Unexpected focus after pausing last paused source: " + activeAfterPauseToEmpty);
        }

        return {
          allChipCount,
          tabTopPermanent,
          tabTopImport,
          tabTopReturn,
          activeAfterClearSearch,
          activeAfterClearFilters,
          activeAfterToggleSourceWithRemaining,
          activeAfterToggleDefaultToEmpty,
          activeAfterDetachedEdit,
        };
      })()
    `);

    expect(result.allChipCount).toBe("4");
    expect(result.tabTopImport).toBe(result.tabTopPermanent);
    expect(result.tabTopReturn).toBe(result.tabTopPermanent);
    expect(result.activeAfterClearSearch).toBe("sources-search-input");
    expect(result.activeAfterClearFilters).toBe("sources-search-input");
    expect(result.activeAfterToggleSourceWithRemaining).toMatch(/^switch:/);
    expect(result.activeAfterToggleDefaultToEmpty).toBe("clear-filters");
    expect(result.activeAfterDetachedEdit).toBe("clear-filters");
  });

  it("maintains >= 4.5:1 computed contrast on active status chip count badges across dark and light modes and chip switches", async () => {
    const result = await session.evaluate<{
      modes: Record<
        "dark" | "light",
        {
          allInitial: {
            ratio: number;
            bgAlpha: number;
            hasTonalPrimary: boolean;
            hasTranslucentOverlay: boolean;
          };
          switchedActive: {
            ratio: number;
            bgAlpha: number;
            hasTonalPrimary: boolean;
            hasTranslucentOverlay: boolean;
          };
          allRevertedHasBorder: boolean;
          allRevertedHasTonalPrimary: boolean;
        }
      >;
    }>(`
      (async () => {
        const wait = (ms = 40) => new Promise((r) => setTimeout(r, ms));
        const canvas = document.createElement("canvas");
        canvas.width = 1;
        canvas.height = 1;
        const ctx = canvas.getContext("2d", { willReadFrequently: true });

        const toRgba = (cssColor) => {
          ctx.clearRect(0, 0, 1, 1);
          ctx.fillStyle = cssColor;
          ctx.fillRect(0, 0, 1, 1);
          const [r, g, b, a] = ctx.getImageData(0, 0, 1, 1).data;
          return { r, g, b, a: a / 255 };
        };

        const relativeLuminance = ({ r, g, b }) => {
          const toLin = (c) => {
            const s = c / 255;
            return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
          };
          return 0.2126 * toLin(r) + 0.7152 * toLin(g) + 0.0722 * toLin(b);
        };

        const contrastRatio = (c1, c2) => {
          const l1 = relativeLuminance(c1);
          const l2 = relativeLuminance(c2);
          const lighter = Math.max(l1, l2);
          const darker = Math.min(l1, l2);
          return (lighter + 0.05) / (darker + 0.05);
        };

        const chipButtons = () =>
          Array.from(
            document.querySelectorAll('[aria-label="Filter sources by status"] button'),
          );
        const findChip = (label) =>
          chipButtons().find((b) => (b.querySelector("span")?.textContent ?? "").trim() === label);

        const measureBadge = (chip) => {
          const badge = chip.querySelectorAll("span")[1];
          const style = getComputedStyle(badge);
          const fg = toRgba(style.color);
          const bg = toRgba(style.backgroundColor);
          return {
            ratio: contrastRatio(fg, bg),
            bgAlpha: bg.a,
            hasTonalPrimary: badge.classList.contains("preset-tonal-primary"),
            hasTranslucentOverlay: badge.className.includes("bg-current/"),
          };
        };

        const applyMode = (mode) => {
          const root = document.documentElement;
          root.dataset.theme = "cerberus";
          root.dataset.mode = mode;
          root.dataset.colorScheme = mode;
          root.classList.toggle("dark", mode === "dark");
          root.style.colorScheme = mode;
        };

        const modes = {};
        for (const mode of ["dark", "light"]) {
          applyMode(mode);
          findChip("All")?.click();
          await wait(50);

          const allChip = findChip("All");
          const allInitial = measureBadge(allChip);

          const activeChip = findChip("Active");
          activeChip?.click();
          await wait(50);

          const switchedActive = measureBadge(activeChip);
          const allBadgeAfterSwitch = allChip.querySelectorAll("span")[1];
          modes[mode] = {
            allInitial,
            switchedActive,
            allRevertedHasBorder:
              allBadgeAfterSwitch.classList.contains("border") &&
              allBadgeAfterSwitch.classList.contains("border-surface-300-700/60"),
            allRevertedHasTonalPrimary:
              allBadgeAfterSwitch.classList.contains("preset-tonal-primary"),
          };
        }

        // Restore default dark mode + All chip
        applyMode("dark");
        findChip("All")?.click();
        await wait(30);

        return { modes };
      })()
    `);

    for (const mode of ["dark", "light"] as const) {
      const m = result.modes[mode];
      expect(m.allInitial.hasTonalPrimary).toBe(true);
      expect(m.allInitial.hasTranslucentOverlay).toBe(false);
      expect(m.allInitial.bgAlpha).toBeCloseTo(1, 2);
      expect(m.allInitial.ratio).toBeGreaterThanOrEqual(4.5);

      expect(m.switchedActive.hasTonalPrimary).toBe(true);
      expect(m.switchedActive.hasTranslucentOverlay).toBe(false);
      expect(m.switchedActive.bgAlpha).toBeCloseTo(1, 2);
      expect(m.switchedActive.ratio).toBeGreaterThanOrEqual(4.5);

      expect(m.allRevertedHasBorder).toBe(true);
      expect(m.allRevertedHasTonalPrimary).toBe(false);
    }
  });

  it("keeps explicit choices and a separate paste draft across review, stale errors and refresh at 320px", async () => {
    await session.setViewport(320, 760);
    const result = await session.evaluate<Record<string, unknown>>(`
      (async () => {
        const wait = () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        const click = async (selector) => {
          const element = document.querySelector(selector);
          if (!element) throw new Error("Missing " + selector);
          element.click();
          await wait();
        };
        const picks = ["a", "b"].map((letter) => ({
          title: "Book " + letter.repeat(110), author: "A. Reader", key: letter.repeat(20),
          reason: "Linked to “" + letter.repeat(150) + "” through community ratings.",
          genres: ["classic"], matched_content_warnings: ["war"],
        }));
        let sent;
        let response = { ratingPicks: picks };
        window.__mockFormAction = async ({ formData }) => {
          sent = Array.from(formData.entries());
          return {
            result: { type: "success", status: 200, data: response },
            apply: () => window.__setSourceResult(response),
          };
        };
        await click("#sources-panel-tab-import");
        await click("#import-mode-tab-paste");
        const draft = document.querySelector('textarea[name="text"]');
        draft.value = "Draft by A. Reader";
        draft.dispatchEvent(new Event("input", { bubbles: true }));
        await click("#import-mode-tab-ratings");
        const preview = 'form[action="?/previewRatingPicks"] button';
        const submit = 'form[aria-label="Import suggestions"] button[type="submit"]';
        const check = 'input[name="ratingBook"]';
        const selected = () => document.querySelectorAll(check + ":checked").length;
        await click(preview);
        const initial = [document.querySelector(submit).disabled, selected()];
        const overflow = document.documentElement.scrollWidth - window.innerWidth;
        await click("fieldset button");
        const all = selected();
        const importAll = document.querySelector(submit).textContent.trim();
        await click("fieldset button");
        await click(check);
        await click('button[aria-controls="rating-list-name"]');
        const shortcut = [document.activeElement?.id, document.querySelector(submit).textContent.trim(), selected()];
        response = { ratingPicksError: true, error: true, message: "Your suggestions changed." };
        await click(submit);
        const posted = sent;
        const failed = [selected(), document.querySelector('[role="alert"]').textContent.trim()];
        response = { ratingPicks: picks.slice(1) };
        await click(preview);
        const refreshed = [selected(), document.querySelector(submit).disabled];
        await click(check);
        response = { ratingListImport: { id: 30, imported: 1, name: "Picks" }, message: "Imported." };
        await click(submit);
        const success = !document.querySelector(check);
        await click("#import-mode-tab-paste");
        return { initial, overflow, all, importAll, shortcut, posted, failed, refreshed, success, draft: document.querySelector('textarea[name="text"]').value };
      })()
    `);
    expect(result.initial).toEqual([true, 0]);
    expect(result.overflow).toBeLessThanOrEqual(1);
    expect(result.all).toBe(2);
    expect(result.importAll).toBe("Import 2 books");
    expect(result.shortcut).toEqual(["rating-list-name", "Import 1 book", 1]);
    expect(result.posted).toEqual([
      ["__profile_id", "profile-1"], ["view", "sources"], ["fromRatings", "1"],
      ["ratingBook", "a".repeat(20)], ["name", ""],
    ]);
    expect(result.failed).toEqual([1, "Your suggestions changed."]);
    expect(result.refreshed).toEqual([0, true]);
    expect(result.success).toBe(true);
    expect(result.draft).toBe("Draft by A. Reader");
  });
});
