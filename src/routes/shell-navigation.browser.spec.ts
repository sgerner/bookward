import type { Plugin } from "vite";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("shell navigation, reactive $app/state, root layout mounting, chunk retries, and live reader ARIA primitives", () => {
  let session: CdpBrowserSession;

  beforeAll(async () => {
    const chunkFaultPlugin: Plugin = {
      name: "bookward-shell-browser-chunk-fault",
      enforce: "post",
      transform(code, id) {
        if (!id.endsWith("src/routes/+page.svelte")) return null;
        const rewritten = code.replace(
          /import\(\s*(['"])#lib\/components\/reader\/([A-Za-z0-9_]+)\.svelte\1\s*\)/g,
          (_match, quote: string, chunkName: string) =>
            `(typeof window !== "undefined" && typeof window.__loadReaderChunk === "function" ? window.__loadReaderChunk(${quote}${chunkName}${quote}, () => import(${quote}#lib/components/reader/${chunkName}.svelte${quote})) : import(${quote}#lib/components/reader/${chunkName}.svelte${quote}))`,
        );
        return rewritten === code ? null : { code: rewritten, map: null };
      },
    };

    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_shell_navigation_entry.svelte.ts",
      plugins: [chunkFaultPlugin],
      files: {
        "src/routes/__virtual_shell_navigation_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import { goto } from "$app/navigation";
          import { page } from "$app/state";
          import RootLayoutHost from "virtual:root-layout-host.svelte";
          import ReaderPage from "./+page.svelte";

          const chunkAttempts: Record<string, number> = {};
          const failingChunks = new Set<string>();

          const makeBook = (id: number, title: string, status: string, score: number) => ({
            id,
            title,
            author: "Author " + id,
            synopsis: "Detailed synopsis for " + title,
            cover_url: "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
            source_url: "https://books.example/" + id,
            source_id: 7,
            source_name: "Speculative Review",
            source_enabled: true,
            quality_status: "accepted",
            published_on: "2026-03-01",
            published_kind: "published",
            genres: ["Science Fiction"],
            series_label: null,
            score,
            metadata_confidence: 0.95,
            explanation: ["Matches long-form space opera preferences."],
            reason: "Matches long-form space opera preferences.",
            status,
            recommendation_run_id: status === "recommended" ? "run-shell-1001" : "",
          });

          const initialData = {
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-shell-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-shell-1001",
            books: [
              makeBook(101, "Ancillary Justice", "recommended", 96),
              makeBook(201, "The Dispossessed", "saved", 93),
            ],
            recommendations_has_more: false,
            recommendation_genres: ["Science Fiction"],
            decisions: [
              makeBook(301, "Piranesi", "maybe_later", 88),
              makeBook(302, "Hyperion", "rejected", 82),
            ],
            decisions_has_more: false,
            decision_genres: ["Science Fiction"],
            history: [
              { id: 401, title: "Dune", author: "Frank Herbert", rating: 5, read_at: "2026-01-15" },
            ],
            readCount: 1,
            shortlistCount: 1,
            candidateCount: 4,
            acceptedCandidateCount: 4,
            priorDecisionCount: 3,
            preparation: { active: false, scanning: false, scoring: false },
            hydrated: {
              discover: true,
              saved: true,
              decisions: true,
              history: true,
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
                name: "Speculative Review",
                label: "Speculative Review",
                url: "https://example.org/feed.xml",
                kind: "web",
                lifecycle: "permanent",
                enabled: 1,
                is_default: 0,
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
              librar_url: "http://librarr.local",
              librar_connected: 1,
              embedding_backend: "local",
              embedding_model: "local-hash-v1",
              embedding_url: "",
              embedding_api_key_set: false,
              librarr_url: "http://librarr.local",
              librarr_api_key_set: true,
              librarr_media_type: "ebook",
              source_sync_interval_hours: 24,
              digest: {
                enabled: false,
                channels: [],
                day: 1,
                time: "08:00",
                timezone: "UTC",
                minimum_score: 90,
                maximum_books: 5,
                only_new: true,
                app_url: "http://bookward.test",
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
              api_tokens: [],
            },
            initialSourcesView: null,
            initialSettingsView: null,
          };

          window.history.replaceState({}, "", "http://bookward.test/");
          page.url = new URL("http://bookward.test/");

          const liveProps = $state({
            data: initialData,
            form: null as Record<string, unknown> | null,
          });

          Object.assign(window, {
            __flush: flushSync,
            __goto: goto,
            __page: page,
            __chunkAttempts: chunkAttempts,
            __failChunks: (names: string[]) => {
              failingChunks.clear();
              for (const name of names) failingChunks.add(name);
            },
            __loadReaderChunk: async (name: string, loader: () => Promise<unknown>) => {
              chunkAttempts[name] = (chunkAttempts[name] ?? 0) + 1;
              if (failingChunks.has(name)) {
                await new Promise((resolve) => setTimeout(resolve, 10));
                throw new TypeError("Chunk offline: " + name);
              }
              return loader();
            },
          });

          mount(RootLayoutHost, {
            target: document.getElementById("app")!,
            props: {
              component: ReaderPage,
              get componentProps() {
                return { data: liveProps.data, form: liveProps.form };
              },
              layoutData: {
                theme: "cerberus",
                themeColor: "#1e293b",
                themeCss: ":root { --shell-test-marker: 1; }",
              },
            },
          });
        `,
      },
    });
    bundle.css += `
      .hidden { display: none; }
      @media (min-width: 40rem) {
        .sm\\:block { display: block; }
        .sm\\:flex { display: flex; }
        .sm\\:hidden { display: none; }
      }
    `;
    session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  it("mounts +layout.svelte, reacts to shallow goto/popstate without chunk retry loops, and exposes ARIA state across live reader primitives", async () => {
    // 1. Verify +layout.svelte mounted: theme-color meta, active profile sync, and capture-phase __profile_id form injection
    const layoutChecks = await session.evaluate<{
      storedProfile: string | null;
      themeColor: string | null;
      hasThemeStyle: boolean;
      injectedProfileId: string | null;
    }>(`(() => {
      const probeForm = document.createElement("form");
      probeForm.addEventListener("submit", (e) => e.preventDefault());
      document.body.appendChild(probeForm);
      probeForm.dispatchEvent(new SubmitEvent("submit", { bubbles: true, cancelable: true }));
      const injected = probeForm.querySelector('input[name="__profile_id"]')?.getAttribute("value") ?? null;
      probeForm.remove();
      return {
        storedProfile: localStorage.getItem("bookward-active-profile"),
        themeColor: document.querySelector('meta[name="theme-color"]')?.getAttribute("content") ?? null,
        hasThemeStyle: Boolean(document.querySelector('style[data-bookward-theme="cerberus"]')),
        injectedProfileId: injected,
      };
    })()`);

    expect(layoutChecks).toEqual({
      storedProfile: "profile-shell-1",
      themeColor: "#121212",
      hasThemeStyle: true,
      injectedProfileId: "profile-shell-1",
    });

    // 2. Verify BookCoverTrigger aria-controls -> #book-rationale-101 and aria-expanded sync in Discover
    const coverSelector = 'article[data-book-card="101"] button[aria-controls="book-rationale-101"]';
    const initialCoverAx = await session.getAxSummary(coverSelector);
    expect(initialCoverAx.role).toBe("button");
    expect(initialCoverAx.name).toBe("Ancillary Justice view details");
    expect(initialCoverAx.expanded).toBe(false);

    const expandedCoverState = await session.evaluate<{
      detailsExists: boolean;
      detailsOpenAfterClick: boolean;
    }>(`(() => {
      const btn = document.querySelector(${JSON.stringify(coverSelector)});
      const details = document.getElementById("book-rationale-101");
      btn.click();
      window.__flush();
      return {
        detailsExists: Boolean(details),
        detailsOpenAfterClick: Boolean(details?.open),
      };
    })()`);
    expect(expandedCoverState).toEqual({
      detailsExists: true,
      detailsOpenAfterClick: true,
    });
    expect((await session.getAxSummary(coverSelector)).expanded).toBe(true);

    // 3. Arm persistent chunk failures and navigate via shallow goto('?view=sources') & goto('?view=settings')
    // Must emit exactly 1 chunk import attempt per failed navigation (no reactive page.shallow loop!) and 2 after Try again.
    const chunkJourney = await session.evaluate<{
      basePageHref: string;
      shallowSourcesHref: string | null;
      sourcesAttemptsOnFailure: number;
      sourcesAttemptsAfterRetry: number;
      settingsAttemptsOnFailure: number;
      settingsAttemptsAfterRetry: number;
      viewAfterBackPopstate: string | null;
    }>(`(async () => {
      window.__failChunks(["SourcesView", "SettingsView"]);
      await window.__goto("?view=sources", { shallow: true });
      window.__flush();

      for (let i = 0; i < 30 && !document.querySelector('[data-view="sources"] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 60));
      const basePageHref = window.__page.url.href;
      const shallowSourcesHref = window.__page.shallow?.url?.href ?? null;
      const sourcesAttemptsOnFailure = window.__chunkAttempts.SourcesView ?? 0;

      window.__failChunks(["SettingsView"]);
      const sourcesRetry = Array.from(
        document.querySelectorAll('[data-view="sources"] button'),
      ).find((b) => b.textContent?.includes("Try again"));
      sourcesRetry.click();
      for (let i = 0; i < 30 && !document.getElementById("sources-panel-tab-permanent"); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const sourcesAttemptsAfterRetry = window.__chunkAttempts.SourcesView ?? 0;

      await window.__goto("?view=settings", { shallow: true });
      window.__flush();
      for (let i = 0; i < 30 && !document.querySelector('[data-view="settings"] [role="alert"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      await new Promise((r) => setTimeout(r, 60));
      const settingsAttemptsOnFailure = window.__chunkAttempts.SettingsView ?? 0;

      window.__failChunks([]);
      const settingsRetry = Array.from(
        document.querySelectorAll('[data-view="settings"] button'),
      ).find((b) => b.textContent?.includes("Try again"));
      settingsRetry.click();
      for (let i = 0; i < 30 && !document.getElementById("librarr-settings"); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const settingsAttemptsAfterRetry = window.__chunkAttempts.SettingsView ?? 0;

      window.history.back();
      for (let i = 0; i < 30 && !document.querySelector('[data-view="sources"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const viewAfterBackPopstate = document.querySelector("[data-view]")?.getAttribute("data-view") ?? null;

      return {
        basePageHref,
        shallowSourcesHref,
        sourcesAttemptsOnFailure,
        sourcesAttemptsAfterRetry,
        settingsAttemptsOnFailure,
        settingsAttemptsAfterRetry,
        viewAfterBackPopstate,
      };
    })()`);

    expect(chunkJourney).toEqual({
      basePageHref: "http://bookward.test/",
      shallowSourcesHref: "http://bookward.test/?view=sources",
      sourcesAttemptsOnFailure: 1,
      sourcesAttemptsAfterRetry: 2,
      settingsAttemptsOnFailure: 1,
      settingsAttemptsAfterRetry: 2,
      viewAfterBackPopstate: "sources",
    });

    // 4. Verify SegmentedTabs AX tree & ArrowLeft/ArrowRight roving focus in SourcesView
    const permTabAx = await session.getAxSummary("#sources-panel-tab-permanent");
    expect(permTabAx.role).toBe("tab");
    expect(permTabAx.selected).toBe(true);

    await session.evaluate(`document.getElementById("sources-panel-tab-permanent").focus()`);
    await session.pressKey("ArrowLeft");
    await session.evaluate(`window.__flush()`);
    expect((await session.getAxSummary("#sources-panel-tab-import")).selected).toBe(true);
    expect(await session.evaluate<string>(`document.activeElement?.id ?? ""`)).toBe(
      "sources-panel-tab-import",
    );

    const pasteTabAx = await session.getAxSummary("#import-mode-tab-paste");
    expect(pasteTabAx.role).toBe("tab");
    expect(pasteTabAx.selected).toBe(true);
    await session.evaluate(`document.getElementById("import-mode-tab-paste").focus()`);
    await session.pressKey("ArrowRight");
    await session.evaluate(`window.__flush()`);
    expect((await session.getAxSummary("#import-mode-tab-check")).selected).toBe(true);

    // 5. Verify ToggleButtonGroup in +page.svelte ("Filter history") and MarkReadModal ("When did you read this book?")
    await session.evaluate(`(async () => {
      await window.__goto("?view=decisions", { shallow: true });
      window.__flush();
    })()`);
    const historyGroupAx = await session.getAxSummary('[role="group"][aria-label="Filter history"]');
    expect(historyGroupAx.role).toBe("group");
    expect(historyGroupAx.name).toBe("Filter history");

    const allChipSelector = '[aria-label="Filter history"] button:nth-of-type(1)';
    const readToggleState = async (selector: string) =>
      session.evaluate<{
        ariaPressed: string | null;
        dataPressed: string | null;
        hasActiveClass: boolean;
        hasCheckSvg: boolean;
      }>(`(() => {
        const btn = document.querySelector(${JSON.stringify(selector)});
        return {
          ariaPressed: btn?.getAttribute("aria-pressed") ?? null,
          dataPressed: btn?.getAttribute("data-pressed") ?? null,
          hasActiveClass: Boolean(btn?.classList.contains("preset-filled-primary-500")),
          hasCheckSvg: Boolean(btn?.querySelector("svg")),
        };
      })()`);

    expect((await session.getAxSummary(allChipSelector)).pressed).toBe("true");
    // Re-activating the active "All" History filter via click, Space, and Enter keeps pressed state and styling
    await session.evaluate(
      `document.querySelector(${JSON.stringify(allChipSelector)}).click(); window.__flush();`,
    );
    expect(await readToggleState(allChipSelector)).toEqual({
      ariaPressed: "true",
      dataPressed: "true",
      hasActiveClass: true,
      hasCheckSvg: true,
    });
    expect((await session.getAxSummary(allChipSelector)).pressed).toBe("true");

    await session.evaluate(
      `document.querySelector(${JSON.stringify(allChipSelector)}).focus()`,
    );
    await session.pressKey(" ");
    await session.evaluate(`window.__flush()`);
    expect(await readToggleState(allChipSelector)).toEqual({
      ariaPressed: "true",
      dataPressed: "true",
      hasActiveClass: true,
      hasCheckSvg: true,
    });

    await session.pressKey("Enter");
    await session.evaluate(`window.__flush()`);
    expect(await readToggleState(allChipSelector)).toEqual({
      ariaPressed: "true",
      dataPressed: "true",
      hasActiveClass: true,
      hasCheckSvg: true,
    });
    expect((await session.getAxSummary(allChipSelector)).pressed).toBe("true");

    await session.pressKey("ArrowRight");
    await session.pressKey("Enter");
    await session.evaluate(`window.__flush()`);
    expect(
      await session.evaluate<string>(
        `document.querySelector('[aria-label="Filter history"] button[aria-pressed="true"]')?.textContent?.trim() ?? ""`,
      ),
    ).toBe("Maybe later");

    // Re-activating the newly active "Maybe later" filter keeps pressed state intact
    const maybeLaterChipSelector = '[aria-label="Filter history"] button:nth-of-type(2)';
    await session.evaluate(
      `document.querySelector(${JSON.stringify(maybeLaterChipSelector)}).click(); window.__flush();`,
    );
    expect(await readToggleState(maybeLaterChipSelector)).toEqual({
      ariaPressed: "true",
      dataPressed: "true",
      hasActiveClass: true,
      hasCheckSvg: true,
    });

    // Open MarkReadModal from Shortlist (?view=saved) and verify its ToggleButtonGroup AX role/name/pressed state
    await session.evaluate(`(async () => {
      await window.__goto("?view=saved", { shallow: true });
      window.__flush();
      const markReadBtn = document.querySelector('button[data-card-action="mark-read"]');
      markReadBtn.click();
      for (let i = 0; i < 30 && !document.querySelector('dialog[open][aria-labelledby="mark-read-title"]'); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
    })()`);
    const timingGroupAx = await session.getAxSummary(
      '[role="group"][aria-labelledby="mark-read-timing-heading"]',
    );
    expect(timingGroupAx.role).toBe("group");
    expect(timingGroupAx.name).toBe("When did you read this book?");
    const pastOptionSelector =
      '[aria-labelledby="mark-read-timing-heading"] button:nth-of-type(2)';
    expect((await session.getAxSummary(pastOptionSelector)).pressed).toBe("false");
    await session.evaluate(`document.querySelector(${JSON.stringify(pastOptionSelector)}).click(); window.__flush();`);
    expect((await session.getAxSummary(pastOptionSelector)).pressed).toBe("true");

    // Re-activating the already-selected "Read in the past" button via click, Space, and Enter keeps aria-pressed aligned with hidden input[name="historical"]
    await session.evaluate(
      `document.querySelector(${JSON.stringify(pastOptionSelector)}).click(); window.__flush();`,
    );
    expect(await readToggleState(pastOptionSelector)).toEqual({
      ariaPressed: "true",
      dataPressed: "true",
      hasActiveClass: true,
      hasCheckSvg: true,
    });
    expect(
      await session.evaluate<string>(
        `document.querySelector('dialog[open][aria-labelledby="mark-read-title"] input[name="historical"]')?.value ?? ""`,
      ),
    ).toBe("1");

    await session.evaluate(
      `document.querySelector(${JSON.stringify(pastOptionSelector)}).focus()`,
    );
    await session.pressKey(" ");
    await session.evaluate(`window.__flush()`);
    expect(await readToggleState(pastOptionSelector)).toEqual({
      ariaPressed: "true",
      dataPressed: "true",
      hasActiveClass: true,
      hasCheckSvg: true,
    });

    await session.pressKey("Enter");
    await session.evaluate(`window.__flush()`);
    expect(await readToggleState(pastOptionSelector)).toEqual({
      ariaPressed: "true",
      dataPressed: "true",
      hasActiveClass: true,
      hasCheckSvg: true,
    });
    expect((await session.getAxSummary(pastOptionSelector)).pressed).toBe("true");
    expect(
      await session.evaluate<string>(
        `document.querySelector('dialog[open][aria-labelledby="mark-read-title"] input[name="historical"]')?.value ?? ""`,
      ),
    ).toBe("1");
  });

  it("supports forceReducedMotion: false in CdpBrowserSession without forcing prefers-reduced-motion", async () => {
    const motionBundle = await compileSvelteClientBundle({
      entryFile: "src/lib/__virtual_motion_probe.ts",
      files: {
        "src/lib/__virtual_motion_probe.ts": `
          import { motionDuration } from "./motion.js";
          (window as unknown as Record<string, unknown>).__motionProbe = {
            prefersReduced: window.matchMedia("(prefers-reduced-motion: reduce)").matches,
            scaledDuration: motionDuration(240),
          };
        `,
      },
    });
    const motionSession = await CdpBrowserSession.launch(
      { width: 1024, height: 768 },
      { forceReducedMotion: false },
    );
    try {
      await motionSession.loadBundle(motionBundle);
      const probe = await motionSession.evaluate<{
        prefersReduced: boolean;
        scaledDuration: number;
      }>(`window.__motionProbe`);
      expect(probe).toEqual({
        prefersReduced: false,
        scaledDuration: 240,
      });
    } finally {
      await motionSession.close();
    }
  });
});
