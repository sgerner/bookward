import type { Plugin } from "vite";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("shell navigation, reactive $app/state, root layout mounting, chunk retries, and live reader ARIA primitives", () => {
  let session: CdpBrowserSession;
  let bundle: Awaited<ReturnType<typeof compileSvelteClientBundle>>;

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

    bundle = await compileSvelteClientBundle({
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
              muted_genres: [{ key: "fantasy", name: "Fantasy" }],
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
      .sr-only {
        position: absolute;
        width: 1px;
        height: 1px;
        padding: 0;
        margin: -1px;
        overflow: hidden;
        clip-path: inset(50%);
        white-space: nowrap;
        border-width: 0;
      }
      @media (min-width: 40rem) {
        .sm\\:block { display: block; }
        .sm\\:flex { display: flex; }
        .sm\\:inline { display: inline; }
        .sm\\:hidden { display: none; }
        .sm\\:not-sr-only {
          position: static;
          width: auto;
          height: auto;
          padding: 0;
          margin: 0;
          overflow: visible;
          clip-path: none;
          white-space: normal;
        }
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

    // 1b. Verify header library search trigger omits aria-label, exposes "Search library" on desktop & mobile, and keeps shortcut metadata
    const searchTriggerSelector = "button[data-library-search-trigger]";
    const desktopSearchTriggerAx = await session.getAxSummary(searchTriggerSelector);
    const desktopSearchTriggerMeta = await session.evaluate<{
      ariaLabel: string | null;
      kbdAriaHidden: string | null;
      keyshortcuts: string | null;
      title: string | null;
      labelText: string;
      labelVisuallyHidden: boolean;
      kbdDisplay: string;
    }>(`(() => {
      const btn = document.querySelector(${JSON.stringify(searchTriggerSelector)});
      const span = btn?.querySelector("span");
      const kbd = btn?.querySelector("kbd");
      const spanStyle = span ? getComputedStyle(span) : null;
      const kbdStyle = kbd ? getComputedStyle(kbd) : null;
      return {
        ariaLabel: btn?.getAttribute("aria-label") ?? null,
        kbdAriaHidden: kbd?.getAttribute("aria-hidden") ?? null,
        keyshortcuts: btn?.getAttribute("aria-keyshortcuts") ?? null,
        title: btn?.getAttribute("title") ?? null,
        labelText: span?.textContent?.trim() ?? "",
        labelVisuallyHidden: Boolean(spanStyle && spanStyle.position === "absolute" && spanStyle.width === "1px" && spanStyle.height === "1px"),
        kbdDisplay: kbdStyle?.display ?? "",
      };
    })()`);
    expect(desktopSearchTriggerAx.role).toBe("button");
    expect(desktopSearchTriggerAx.name).toBe("Search library");
    expect(desktopSearchTriggerMeta).toEqual({
      ariaLabel: null,
      kbdAriaHidden: "true",
      keyshortcuts: "Meta+K Control+K",
      title: "Search library (⌘K / Ctrl+K)",
      labelText: "Search library",
      labelVisuallyHidden: false,
      kbdDisplay: "inline",
    });

    await session.evaluate(`(() => {
      if (!document.querySelector('meta[name="viewport"]')) {
        const meta = document.createElement("meta");
        meta.name = "viewport";
        meta.content = "width=device-width, initial-scale=1";
        document.head.appendChild(meta);
      }
    })()`);
    await session.setViewport(390, 844);
    try {
      const mobileSearchTriggerAx = await session.getAxSummary(searchTriggerSelector);
      const mobileSearchTriggerMeta = await session.evaluate<{
        ariaLabel: string | null;
        labelText: string;
        labelVisuallyHidden: boolean;
        kbdDisplay: string;
      }>(`(() => {
        const btn = document.querySelector(${JSON.stringify(searchTriggerSelector)});
        const span = btn?.querySelector("span");
        const kbd = btn?.querySelector("kbd");
        const spanStyle = span ? getComputedStyle(span) : null;
        const kbdStyle = kbd ? getComputedStyle(kbd) : null;
        return {
          ariaLabel: btn?.getAttribute("aria-label") ?? null,
          labelText: span?.textContent?.trim() ?? "",
          labelVisuallyHidden: Boolean(spanStyle && spanStyle.position === "absolute" && spanStyle.width === "1px" && spanStyle.height === "1px"),
          kbdDisplay: kbdStyle?.display ?? "",
        };
      })()`);
      expect(mobileSearchTriggerAx.role).toBe("button");
      expect(mobileSearchTriggerAx.name).toBe("Search library");
      expect(mobileSearchTriggerMeta).toEqual({
        ariaLabel: null,
        labelText: "Search library",
        labelVisuallyHidden: true,
        kbdDisplay: "none",
      });
    } finally {
      await session.setViewport(1280, 900);
    }

    // 2. Verify the cover opens the Details dialog with its rationale, and aria-expanded follows
    const coverSelector = 'article[data-book-card="101"] button[aria-labelledby][aria-expanded]';
    const initialCoverAx = await session.getAxSummary(coverSelector);
    expect(initialCoverAx.role).toBe("button");
    expect(initialCoverAx.name).toBe("Ancillary Justice view details");
    expect(initialCoverAx.expanded).toBe(false);

    const expandedCoverState = await session.evaluate<{
      detailsExists: boolean;
      detailsOpenAfterClick: boolean;
    }>(`(async () => {
      document.querySelector(${JSON.stringify(coverSelector)}).click();
      for (let i = 0; i < 40 && !document.getElementById("book-rationale-101"); i++) {
        await new Promise((r) => setTimeout(r, 15));
      }
      const details = document.getElementById("book-rationale-101");
      return {
        detailsExists: Boolean(details),
        detailsOpenAfterClick: Boolean(details?.open),
      };
    })()`);
    expect(expandedCoverState).toEqual({
      detailsExists: true,
      detailsOpenAfterClick: true,
    });
    expect(
      await session.evaluate<string>(
        `document.querySelector(${JSON.stringify(coverSelector)}).getAttribute("aria-expanded")`,
      ),
    ).toBe("true");
    await session.closeDetails();
    expect((await session.getAxSummary(coverSelector)).expanded).toBe(false);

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
    expect((await session.getAxSummary("#import-mode-tab-ratings")).selected).toBe(true);
    expect(await session.evaluate<string>(`document.activeElement?.id ?? ""`)).toBe(
      "import-mode-tab-ratings",
    );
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

    const allChipSelector = '[aria-label="Filter history"] button[aria-pressed="true"]';
    expect((await session.getAxSummary(allChipSelector)).pressed).toBe("true");
    await session.evaluate(
      `document.querySelector('[aria-label="Filter history"] button').focus()`,
    );
    await session.pressKey("ArrowRight");
    await session.pressKey("Enter");
    await session.evaluate(`window.__flush()`);
    expect(
      await session.evaluate<string>(
        `document.querySelector('[aria-label="Filter history"] button[aria-pressed="true"]')?.textContent?.trim() ?? ""`,
      ),
    ).toBe("Waiting");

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
  });

  it("preserves login next and forced password transitions while enforcing signed-in cross-tab profile isolation", async () => {
    const locationSpyPlugin: Plugin = {
      name: "bookward-layout-location-spy",
      enforce: "post",
      transform(code, id) {
        if (!id.endsWith("src/routes/+layout.svelte")) return null;
        const rewritten = code
          .replace(/window\.location\.replace\(/g, "window.__navSpy.replace(")
          .replace(/window\.location\.reload\(/g, "window.__navSpy.reload(");
        return rewritten === code ? null : { code: rewritten, map: null };
      },
    };

    const profileBundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_profile_transitions_entry.svelte.ts",
      plugins: [locationSpyPlugin],
      files: {
        "src/routes/__virtual_profile_probe_child.svelte": `
          <script lang="ts">
            let { data }: { data?: { user?: { profile_id?: string } | null } } = $props();
          </script>
          <div data-profile-probe>{data?.user?.profile_id ?? "unauthenticated"}</div>
        `,
        "src/routes/__virtual_profile_transitions_entry.svelte.ts": `
          import { flushSync, mount } from "svelte";
          import RootLayoutHost from "virtual:root-layout-host.svelte";
          import ProfileProbeChild from "./__virtual_profile_probe_child.svelte";

          type NavCall = { kind: "replace"; url: string } | { kind: "reload" };
          type BroadcastPayload = { type?: string; profile_id?: string };

          const navCalls: NavCall[] = [];
          const receivedBroadcasts: BroadcastPayload[] = [];
          const peerChannel = new BroadcastChannel("bookward-profile");
          peerChannel.addEventListener("message", (event: MessageEvent<BroadcastPayload>) => {
            receivedBroadcasts.push(event.data);
          });

          localStorage.setItem("bookward-active-profile", "profile-stale");
          window.history.replaceState({}, "", "http://bookward.test/login?next=%2F%3Fview%3Dsaved");

          const liveProps = $state<{
            data: { user: { profile_id: string; must_change_password?: boolean } | null };
          }>({
            data: { user: null },
          });

          Object.assign(window, {
            __navSpy: {
              replace(url: string) {
                navCalls.push({ kind: "replace", url });
              },
              reload() {
                navCalls.push({ kind: "reload" });
              },
            },
            __navCalls: navCalls,
            __receivedBroadcasts: receivedBroadcasts,
            __resetSpies() {
              navCalls.length = 0;
              receivedBroadcasts.length = 0;
            },
            __setRouteAndUser(
              pathWithSearch: string,
              user: { profile_id: string; must_change_password?: boolean } | null,
            ) {
              window.history.replaceState({}, "", "http://bookward.test" + pathWithSearch);
              liveProps.data = { user };
              flushSync();
            },
            __postPeerMessage(payload: BroadcastPayload) {
              peerChannel.postMessage(payload);
            },
          });

          mount(RootLayoutHost, {
            target: document.getElementById("app")!,
            props: {
              component: ProfileProbeChild,
              get componentProps() {
                return { data: liveProps.data };
              },
              layoutData: {
                theme: "cerberus",
                themeColor: "#1e293b",
                themeCss: "",
              },
            },
          });
          flushSync();
        `,
      },
    });

    const profileSession = await CdpBrowserSession.launch({ width: 1024, height: 768 });
    try {
      await profileSession.loadBundle(profileBundle);

      // 1. Stale localStorage is cleared on unauthenticated /login?next=... and SPA login to /?view=saved preserves the target
      const staleLoginResult = await profileSession.evaluate<{
        clearedOnMount: string | null;
        navCallsAfterMount: Array<{ kind: string; url?: string }>;
        pathAfterLogin: string;
        storedAfterLogin: string | null;
        navCallsAfterLogin: Array<{ kind: string; url?: string }>;
        broadcastsAfterLogin: Array<{ type?: string; profile_id?: string }>;
      }>(`(async () => {
        const clearedOnMount = localStorage.getItem("bookward-active-profile");
        const navCallsAfterMount = [...window.__navCalls];
        window.__resetSpies();
        window.__setRouteAndUser("/?view=saved", { profile_id: "profile-alice", must_change_password: false });
        await new Promise((r) => setTimeout(r, 40));
        return {
          clearedOnMount,
          navCallsAfterMount,
          pathAfterLogin: window.location.pathname + window.location.search,
          storedAfterLogin: localStorage.getItem("bookward-active-profile"),
          navCallsAfterLogin: [...window.__navCalls],
          broadcastsAfterLogin: [...window.__receivedBroadcasts],
        };
      })()`);

      expect(staleLoginResult).toEqual({
        clearedOnMount: null,
        navCallsAfterMount: [],
        pathAfterLogin: "/?view=saved",
        storedAfterLogin: "profile-alice",
        navCallsAfterLogin: [],
        broadcastsAfterLogin: [{ type: "profile", profile_id: "profile-alice" }],
      });

      // 2. Forced password change login preserves /account?force_password_change=1&next=%2Fadmin
      const forcedPasswordResult = await profileSession.evaluate<{
        clearedOnLogout: string | null;
        pathAfterForcedLogin: string;
        storedAfterForcedLogin: string | null;
        navCallsAfterForcedLogin: Array<{ kind: string; url?: string }>;
        broadcastsAfterForcedLogin: Array<{ type?: string; profile_id?: string }>;
      }>(`(async () => {
        window.__resetSpies();
        window.__setRouteAndUser("/login?next=%2Fadmin", null);
        const clearedOnLogout = localStorage.getItem("bookward-active-profile");
        window.__resetSpies();
        window.__setRouteAndUser("/account?force_password_change=1&next=%2Fadmin", {
          profile_id: "profile-bob",
          must_change_password: true,
        });
        await new Promise((r) => setTimeout(r, 40));
        return {
          clearedOnLogout,
          pathAfterForcedLogin: window.location.pathname + window.location.search,
          storedAfterForcedLogin: localStorage.getItem("bookward-active-profile"),
          navCallsAfterForcedLogin: [...window.__navCalls],
          broadcastsAfterForcedLogin: [...window.__receivedBroadcasts],
        };
      })()`);

      expect(forcedPasswordResult).toEqual({
        clearedOnLogout: null,
        pathAfterForcedLogin: "/account?force_password_change=1&next=%2Fadmin",
        storedAfterForcedLogin: "profile-bob",
        navCallsAfterForcedLogin: [],
        broadcastsAfterForcedLogin: [{ type: "profile", profile_id: "profile-bob" }],
      });

      // 3. Unauthenticated /login?next=... ignores logout & malformed profile broadcasts, and reloads on valid profile broadcast
      const unauthBroadcastResult = await profileSession.evaluate<{
        navCallsAfterLogoutAndMalformed: Array<{ kind: string; url?: string }>;
        pathStillPreserved: string;
        navCallsAfterValidProfile: Array<{ kind: string; url?: string }>;
      }>(`(async () => {
        window.__setRouteAndUser("/login?next=%2F%3Fview%3Dsaved", null);
        window.__resetSpies();
        window.__postPeerMessage({ type: "logout" });
        window.__postPeerMessage({ type: "profile" });
        window.__postPeerMessage({ type: "profile", profile_id: "" });
        await new Promise((r) => setTimeout(r, 900));
        const navCallsAfterLogoutAndMalformed = [...window.__navCalls];
        const pathStillPreserved = window.location.pathname + window.location.search;
        window.__postPeerMessage({ type: "profile", profile_id: "profile-carol" });
        await new Promise((r) => setTimeout(r, 40));
        return {
          navCallsAfterLogoutAndMalformed,
          pathStillPreserved,
          navCallsAfterValidProfile: [...window.__navCalls],
        };
      })()`);

      expect(unauthBroadcastResult).toEqual({
        navCallsAfterLogoutAndMalformed: [],
        pathStillPreserved: "/login?next=%2F%3Fview%3Dsaved",
        navCallsAfterValidProfile: [{ kind: "reload" }],
      });

      // 4. Signed-in tabs still replace('/') on same-tab switch, stale localStorage mismatch, and cross-tab profile broadcast, and replace('/login') on logout broadcast
      const signedInResult = await profileSession.evaluate<{
        sameTabSwitchCalls: Array<{ kind: string; url?: string }>;
        staleStorageMismatchCalls: Array<{ kind: string; url?: string }>;
        crossTabProfileCalls: Array<{ kind: string; url?: string }>;
        crossTabLogoutCalls: Array<{ kind: string; url?: string }>;
      }>(`(async () => {
        window.__setRouteAndUser("/", { profile_id: "profile-alice", must_change_password: false });
        window.__resetSpies();

        // Same-tab cross-account switch while signed in
        window.__setRouteAndUser("/?view=saved", { profile_id: "profile-bob", must_change_password: false });
        const sameTabSwitchCalls = [...window.__navCalls];

        // Reset cleanly to profile-alice, then simulate another tab overwriting localStorage
        window.__setRouteAndUser("/login", null);
        window.__setRouteAndUser("/", { profile_id: "profile-alice", must_change_password: false });
        window.__resetSpies();
        localStorage.setItem("bookward-active-profile", "profile-other");
        window.__setRouteAndUser("/?view=saved", { profile_id: "profile-alice", must_change_password: false });
        const staleStorageMismatchCalls = [...window.__navCalls];

        // Cross-tab profile broadcast for a different account while signed in
        localStorage.setItem("bookward-active-profile", "profile-alice");
        window.__resetSpies();
        window.__postPeerMessage({ type: "profile", profile_id: "profile-carol" });
        await new Promise((r) => setTimeout(r, 40));
        const crossTabProfileCalls = [...window.__navCalls];

        // Cross-tab logout broadcast while signed in
        window.__resetSpies();
        window.__postPeerMessage({ type: "logout" });
        await new Promise((r) => setTimeout(r, 900));
        const crossTabLogoutCalls = [...window.__navCalls];

        return {
          sameTabSwitchCalls,
          staleStorageMismatchCalls,
          crossTabProfileCalls,
          crossTabLogoutCalls,
        };
      })()`);

      expect(signedInResult).toEqual({
        sameTabSwitchCalls: [{ kind: "replace", url: "/" }],
        staleStorageMismatchCalls: [{ kind: "replace", url: "/" }],
        crossTabProfileCalls: [{ kind: "replace", url: "/" }],
        crossTabLogoutCalls: [{ kind: "replace", url: "/login" }],
      });
    } finally {
      await profileSession.close();
    }
  });

  it("routes Discover muted-genre and semantic-search Settings links to their target tabs and focuses each section", async () => {
    const jumpSession = await CdpBrowserSession.launch(
      {
        width: 1280,
        height: 900,
      },
      {
        onRequest: (req) => {
          const url = req.url;
          if (url.pathname === "/api/recommendations") {
            const isSemantic = url.searchParams.get("search_mode") === "semantic";
            const isSaved = url.searchParams.get("status") === "saved";
            const semanticSearch = isSemantic
              ? isSaved
                ? {
                    requested_mode: "semantic",
                    effective_mode: "literal",
                    status: "fallback",
                    reason: "unsupported_backend",
                  }
                : {
                    requested_mode: "semantic",
                    effective_mode: "semantic",
                    status: "active",
                    reason: null,
                    literal_candidates: 4,
                  }
              : null;
            return {
              status: 200,
              body: JSON.stringify({
                items: [],
                has_more: false,
                recommendation_run_id: "run-shell-1001",
                ...(semanticSearch ? { semantic_search: semanticSearch } : {}),
              }),
            };
          }
          return null;
        },
      },
    );
    try {
      await jumpSession.loadBundle(bundle);
      const result = await jumpSession.evaluate<{
        mutedNoticeVisible: boolean;
        mutedJump: {
          activeView: string | null;
          preferencesTabSelected: string | null;
          libraryTabSelected: string | null;
          mutedGenresHidden: boolean;
          mutedGenresTabIndex: string | null;
          activeElementId: string | null;
        };
        embeddingJump: {
          activeView: string | null;
          recommendationsTabSelected: string | null;
          embeddingFormHidden: boolean;
          embeddingTabIndex: string | null;
          activeElementId: string | null;
        };
      }>(`(async () => {
        await window.__goto("/?genre=Fantasy", { shallow: true });
        window.__flush();
        for (let i = 0; i < 40 && !document.querySelector("[data-muted-genre-filter-notice]"); i++) {
          await new Promise((r) => setTimeout(r, 15));
        }
        const notice = document.querySelector("[data-muted-genre-filter-notice]");
        const mutedNoticeVisible = Boolean(notice);
        const manageButton = Array.from(
          notice?.parentElement?.querySelectorAll("button") ?? [],
        ).find((btn) => btn.textContent?.includes("Manage in Settings"));
        if (!(manageButton instanceof HTMLButtonElement)) {
          throw new Error("Manage in Settings button not found in muted-genre warning banner");
        }
        manageButton.click();
        for (
          let i = 0;
          i < 60 &&
          (document.activeElement?.id !== "muted-genres-settings" ||
            document.getElementById("settings-tab-preferences")?.getAttribute("aria-selected") !== "true");
          i++
        ) {
          await new Promise((r) => setTimeout(r, 15));
        }
        const mutedSection = document.getElementById("muted-genres-settings");
        const mutedJump = {
          activeView: document.querySelector("[data-view]")?.getAttribute("data-view") ?? null,
          preferencesTabSelected:
            document.getElementById("settings-tab-preferences")?.getAttribute("aria-selected") ?? null,
          libraryTabSelected:
            document.getElementById("settings-tab-library")?.getAttribute("aria-selected") ?? null,
          mutedGenresHidden: Boolean(mutedSection?.hidden),
          mutedGenresTabIndex: mutedSection?.getAttribute("tabindex") ?? null,
          activeElementId: document.activeElement?.id ?? null,
        };

        await window.__goto("/?view=discover", { shallow: true });
        window.__flush();
        const discoverSemanticToggle = document.querySelector("[data-semantic-search-toggle]");
        if (!(discoverSemanticToggle instanceof HTMLButtonElement)) {
          throw new Error("Discover semantic search toggle not found");
        }
        discoverSemanticToggle.click();
        const discoverSearchInput = document.querySelector('input[aria-label="Search recommendations"]');
        if (!(discoverSearchInput instanceof HTMLInputElement)) {
          throw new Error("Discover search input not found");
        }
        discoverSearchInput.value = "space opera";
        discoverSearchInput.dispatchEvent(new Event("input", { bubbles: true }));
        for (let i = 0; i < 120 && !document.querySelector("[data-semantic-search-notice]"); i++) {
          await new Promise((r) => setTimeout(r, 20));
        }
        const discoverPartialNotice = document.querySelector("[data-semantic-search-notice]");
        if (!discoverPartialNotice?.textContent?.includes("Semantic search is on. We searched 4 books by text because their indexes weren’t ready.")) {
          throw new Error("Discover partial semantic coverage notice not found");
        }

        await window.__goto("/?view=saved", { shallow: true });
        window.__flush();
        for (let i = 0; i < 40 && !document.querySelector("[data-semantic-search-toggle]"); i++) {
          await new Promise((r) => setTimeout(r, 15));
        }
        const semanticToggle = document.querySelector("[data-semantic-search-toggle]");
        if (!(semanticToggle instanceof HTMLButtonElement)) {
          throw new Error("Semantic search toggle not found");
        }
        semanticToggle.click();
        const searchInput = document.querySelector('input[aria-label="Search shortlist"]');
        if (!(searchInput instanceof HTMLInputElement)) {
          throw new Error("Shortlist search input not found");
        }
        searchInput.value = "space opera";
        searchInput.dispatchEvent(new Event("input", { bubbles: true }));
        for (let i = 0; i < 120 && !document.querySelector("[data-semantic-settings-link]"); i++) {
          await new Promise((r) => setTimeout(r, 20));
        }
        const embeddingLink = document.querySelector("[data-semantic-settings-link]");
        if (!(embeddingLink instanceof HTMLButtonElement)) {
          throw new Error("Open Settings button not found in semantic search fallback notice");
        }
        embeddingLink.click();
        for (
          let i = 0;
          i < 60 &&
          (document.activeElement?.id !== "embedding-settings" ||
            document.getElementById("settings-tab-recommendations")?.getAttribute("aria-selected") !== "true");
          i++
        ) {
          await new Promise((r) => setTimeout(r, 15));
        }
        const embeddingForm = document.getElementById("embedding-settings");
        const embeddingSection = embeddingForm?.closest("section");
        const embeddingJump = {
          activeView: document.querySelector("[data-view]")?.getAttribute("data-view") ?? null,
          recommendationsTabSelected:
            document.getElementById("settings-tab-recommendations")?.getAttribute("aria-selected") ?? null,
          embeddingFormHidden: Boolean(embeddingForm?.hidden || embeddingSection?.hidden),
          embeddingTabIndex: embeddingForm?.getAttribute("tabindex") ?? null,
          activeElementId: document.activeElement?.id ?? null,
        };

        return {
          mutedNoticeVisible,
          mutedJump,
          embeddingJump,
        };
      })()`);

      expect(result).toEqual({
        mutedNoticeVisible: true,
        mutedJump: {
          activeView: "settings",
          preferencesTabSelected: "true",
          libraryTabSelected: "false",
          mutedGenresHidden: false,
          mutedGenresTabIndex: "-1",
          activeElementId: "muted-genres-settings",
        },
        embeddingJump: {
          activeView: "settings",
          recommendationsTabSelected: "true",
          embeddingFormHidden: false,
          embeddingTabIndex: "-1",
          activeElementId: "embedding-settings",
        },
      });
    } finally {
      await jumpSession.close();
    }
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
