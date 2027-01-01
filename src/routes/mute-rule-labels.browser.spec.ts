import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

describe("Personal mute rule label mode in Discover, Shortlist, card menu, and Settings", () => {
  let session: CdpBrowserSession;
  const submittedFormActions: Array<{
    action: string;
    fields: Record<string, string>;
  }> = [];

  async function waitForCondition(expression: string, label: string) {
    const ok = await session.evaluate<boolean>(`(async () => {
      const deadline = Date.now() + 5000;
      while (Date.now() < deadline) {
        if (${expression}) return true;
        await new Promise((resolve) => setTimeout(resolve, 20));
      }
      return Boolean(${expression});
    })()`);
    if (!ok) {
      const debugText = await session.evaluate<string>(
        `JSON.stringify({ href: location.href, text: document.body.innerText.slice(0, 600) })`,
      );
      expect(ok, `Timed out waiting for: ${label}\nPage: ${debugText}`).toBe(
        true,
      );
    }
  }

  const makeBook = (
    id: number,
    title: string,
    author: string,
    opts: {
      genres?: string[];
      series_label?: string | null;
      series_name?: string | null;
      status?: string;
      matched_content_warnings?: string[];
      matched_personal_labels?: Array<{
        kind: "author" | "series" | "genre";
        key: string;
        name: string;
        label: string;
      }>;
    } = {},
  ) => ({
    id,
    title,
    author,
    synopsis: `Synopsis for ${title}`,
    cover_url: "",
    source_url: `https://books.example/${id}`,
    source_id: 7,
    source_name: "Speculative Review",
    source_enabled: true,
    quality_status: "accepted",
    published_on: "2026-04-01",
    published_kind: "published",
    genres: opts.genres ?? ["Science Fiction"],
    series_label: opts.series_label ?? null,
    series_name: opts.series_name ?? null,
    score: 94,
    metadata_confidence: 0.95,
    explanation: ["High reader affinity"],
    reason: "High reader affinity",
    status: opts.status ?? "recommended",
    content_warnings: null,
    matched_content_warnings: opts.matched_content_warnings ?? [],
    matched_personal_labels: opts.matched_personal_labels ?? [],
    recommendation_run_id:
      (opts.status ?? "recommended") === "recommended" ? "run-ssr-1" : "",
  });

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_mute_rule_labels_entry.svelte.ts",
      files: {
        "src/routes/__virtual_mute_rule_labels_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { goto } from "$app/navigation";
          import { page, setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";

          (window as unknown as Record<string, unknown>).__enableNetworkFormActions = true;

          const buildReaderData = (overrides: Record<string, unknown> = {}) => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-mute-labels-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-ssr-1",
            books: [],
            recommendations_has_more: false,
            recommendation_genres: ["Fantasy", "Horror", "Science Fiction"],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [
              { id: 11, title: "Dune", author: "Frank Herbert", rating: 5, read_at: "2026-01-15" },
            ],
            readCount: 1,
            shortlistCount: 0,
            candidateCount: 10,
            acceptedCandidateCount: 10,
            priorDecisionCount: 0,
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
              librar_url: "",
              librar_connected: 0,
              embedding_backend: "local",
              embedding_model: "local-hash-v1",
              embedding_url: "",
              embedding_api_key_set: false,
              librarr_url: "",
              librarr_api_key_set: false,
              librarr_media_type: "ebook",
              source_sync_interval_hours: 24,
              followed_authors: [],
              muted_authors: [],
              muted_series: [],
              muted_genres: [],
              content_warning_terms: [],
              content_warning_mode: "flag",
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
            ...overrides,
          });

          const liveData = $state({ value: buildReaderData() });
          let activeMount: Record<string, unknown> | null = null;

          function mountReader(
            overrides: Record<string, unknown> = {},
            mountUrl = "http://bookward.test/?view=discover",
          ) {
            const target = document.getElementById("app")!;
            if (activeMount) {
              unmount(activeMount);
              activeMount = null;
            }
            target.innerHTML = "";
            const base = buildReaderData();
            liveData.value = {
              ...base,
              ...overrides,
              profile: {
                ...base.profile,
                ...((overrides.profile as Record<string, unknown>) ?? {}),
              },
            };
            window.history.replaceState({}, "", mountUrl);
            setHarnessPage({
              url: new URL(mountUrl),
              shallow: null,
              status: 200,
              error: null,
              form: null,
            });
            activeMount = mount(ReaderPage, {
              target,
              props: {
                get data() {
                  return liveData.value;
                },
                get form() {
                  return page.form;
                },
              },
            });
            flushSync();
          }

          Object.assign(window, {
            __flush: flushSync,
            __mountReader: mountReader,
            __navigateTo: async (urlStr: string) => {
              await goto(urlStr, { shallow: true, replaceState: true });
              flushSync();
            },
          });
        `,
      },
    });

    const parseFormFields = (postData: string | undefined): Record<string, string> => {
      const fields: Record<string, string> = {};
      if (!postData) return fields;
      if (postData.includes("Content-Disposition: form-data")) {
        const regex = /name="([^"]+)"\r?\n\r?\n([\s\S]*?)(?=\r?\n--|$)/g;
        let match: RegExpExecArray | null;
        while ((match = regex.exec(postData)) !== null) {
          fields[match[1]] = match[2];
        }
        return fields;
      }
      const params = new URLSearchParams(postData);
      for (const [k, v] of params.entries()) {
        fields[k] = v;
      }
      return fields;
    };

    session = await CdpBrowserSession.launch(
      { width: 1280, height: 900 },
      {
        onRequest: async (request) => {
          const url = request.url;
          if (request.method === "POST" && url.search.startsWith("?/")) {
            const action = url.search.slice(2).split("&")[0];
            const fields = parseFormFields(request.postData);
            submittedFormActions.push({ action, fields });

            if (action === "muteAuthor") {
              const name = fields.author ?? "";
              const key = name.trim().toLowerCase();
              const mode = fields.mode === "label" ? "label" : "hide";
              const labelText = (fields.label_text ?? "").trim();
              const entry = {
                key,
                name,
                ...(mode === "label" ? { mode: "label" } : {}),
                ...(labelText ? { label_text: labelText } : {}),
              };
              return {
                status: 200,
                body: JSON.stringify({
                  type: "success",
                  status: 200,
                  data: {
                    message:
                      mode === "label"
                        ? `Label rule saved for ${name}.`
                        : `Muted ${name}.`,
                    delta: {
                      profile: { muted_authors: [entry] },
                    },
                  },
                }),
              };
            }

            if (action === "muteGenre") {
              const name = fields.genre ?? "";
              const key = name.trim().toLowerCase();
              const mode = fields.mode === "label" ? "label" : "hide";
              const labelText = (fields.label_text ?? "").trim();
              const entry = {
                key,
                name,
                ...(mode === "label" ? { mode: "label" } : {}),
                ...(labelText ? { label_text: labelText } : {}),
              };
              return {
                status: 200,
                body: JSON.stringify({
                  type: "success",
                  status: 200,
                  data: {
                    message:
                      mode === "label"
                        ? `Label rule saved for ${name}.`
                        : `Muted ${name}.`,
                    delta: {
                      profile: { muted_genres: [entry] },
                    },
                  },
                }),
              };
            }
          }
          return undefined;
        },
      },
    );
    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  it("renders personal rule badges next to content warnings on Discover and Shortlist cards", async () => {
    const discoverBook = makeBook(101, "Harrow the Ninth", "Tamsyn Muir", {
      genres: ["Horror", "Science Fiction"],
      series_label: "The Locked Tomb #2",
      series_name: "The Locked Tomb",
      matched_content_warnings: ["Grief"],
      matched_personal_labels: [
        {
          kind: "author",
          key: "tamsyn muir",
          name: "Tamsyn Muir",
          label: "Wait for paperback",
        },
        {
          kind: "series",
          key: "the locked tomb",
          name: "The Locked Tomb",
          label: "The Locked Tomb",
        },
      ],
    });
    const shortlistBook = makeBook(202, "Nona the Ninth", "Tamsyn Muir", {
      status: "saved",
      genres: ["True Crime", "Horror"],
      matched_personal_labels: [
        {
          kind: "author",
          key: "tamsyn muir",
          name: "Tamsyn Muir",
          label: "Wait for paperback",
        },
      ],
    });

    await session.evaluate(`(() => {
      window.__mountReader({
        books: ${JSON.stringify([discoverBook, shortlistBook])},
        shortlistCount: 1,
        profile: {
          muted_authors: [{ key: "tamsyn muir", name: "Tamsyn Muir", mode: "label", label_text: "Wait for paperback" }],
          muted_series: [{ key: "the locked tomb", name: "The Locked Tomb", author_keys: ["tamsyn muir"], mode: "label" }],
          muted_genres: [{ key: "true crime", name: "True Crime", mode: "hide" }],
          content_warning_terms: [{ key: "grief", name: "Grief" }],
          content_warning_mode: "flag",
        },
      }, "http://bookward.test/?view=discover");
    })()`);

    await waitForCondition(
      `document.querySelectorAll('[data-personal-rule-badge]').length >= 2`,
      "Discover personal rule badges rendered",
    );

    const discoverBadges = await session.evaluate<string[]>(
      `Array.from(document.querySelectorAll('[data-personal-rule-badge]')).map((el) => el.textContent?.trim() ?? '')`,
    );
    expect(discoverBadges).toContain("Wait for paperback");
    expect(discoverBadges).toContain("The Locked Tomb");

    // Navigate to Shortlist: book matching BOTH hide (True Crime) and label (Tamsyn Muir) stays visible with its label badge
    await session.evaluate(`window.__navigateTo("http://bookward.test/?view=saved")`);
    await waitForCondition(
      `document.body.innerText.includes("Nona the Ninth") && document.querySelectorAll('[data-personal-rule-badge]').length >= 1`,
      "Shortlist book with personal rule badge rendered",
    );
    const shortlistBadges = await session.evaluate<string[]>(
      `Array.from(document.querySelectorAll('[data-personal-rule-badge]')).map((el) => el.textContent?.trim() ?? '')`,
    );
    expect(shortlistBadges).toContain("Wait for paperback");
  });

  it("creates a label rule directly from the card overflow menu without hiding the book", async () => {
    submittedFormActions.length = 0;
    const book = makeBook(303, "Piranesi", "Susanna Clarke", {
      genres: ["Fantasy"],
    });

    await session.evaluate(`(() => {
      window.__mountReader({
        books: ${JSON.stringify([book])},
        profile: {
          muted_authors: [],
          muted_series: [],
          muted_genres: [],
        },
      }, "http://bookward.test/?view=discover");
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('button[aria-label="More options for Piranesi"]'))`,
      "Card overflow menu trigger rendered",
    );

    // Open overflow menu and click "Label author"
    await session.evaluate(`(() => {
      const trigger = document.querySelector('button[aria-label="More options for Piranesi"]');
      trigger?.click();
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-card-action="label-author"]'))`,
      "Label author menu item visible",
    );

    await session.evaluate(`(() => {
      const btn = document.querySelector('[data-card-action="label-author"]');
      btn?.click();
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-card-label-rule-form="303"] input[name="label_text"]'))`,
      "Inline custom badge text form visible",
    );

    await session.evaluate(`(() => {
      const input = document.querySelector('[data-card-label-rule-form="303"] input[name="label_text"]');
      const form = input?.closest('form');
      if (input instanceof HTMLInputElement && form instanceof HTMLFormElement) {
        input.value = "Library hold";
        input.dispatchEvent(new Event('input', { bubbles: true }));
        form.requestSubmit();
      }
    })()`);

    await waitForCondition(
      `Array.from(document.querySelectorAll('[data-personal-rule-badge]')).some((el) => el.textContent?.trim() === 'Library hold')`,
      "Optimistic personal rule badge appears on card without hiding it",
    );

    const cardStillVisible = await session.evaluate<boolean>(
      `document.body.innerText.includes("Piranesi")`,
    );
    expect(cardStillVisible).toBe(true);
    expect(
      submittedFormActions.some(
        (a) =>
          a.action === "muteAuthor" &&
          a.fields.mode === "label" &&
          a.fields.label_text === "Library hold",
      ),
    ).toBe(true);
  });

  it("toggles Hide vs Label mode and edits custom badge text in Settings", async () => {
    submittedFormActions.length = 0;

    await session.evaluate(`(() => {
      window.__mountReader({
        books: [],
        profile: {
          muted_authors: [{ key: "tamsyn muir", name: "Tamsyn Muir" }],
          muted_series: [],
          muted_genres: [{ key: "horror", name: "Horror", mode: "label", label_text: "Daytime read" }],
        },
      }, "http://bookward.test/?view=settings");
    })()`);

    // Open Preferences tab inside Settings
    await waitForCondition(
      `Array.from(document.querySelectorAll('button[role="tab"]')).some((el) => el.textContent?.trim() === 'Preferences')`,
      "Settings Preferences tab visible",
    );
    await session.evaluate(`(() => {
      const tab = Array.from(document.querySelectorAll('button[role="tab"]')).find(
        (el) => el.textContent?.trim() === 'Preferences',
      );
      tab?.click();
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-mute-author-mode="tamsyn muir:label"]')) && Boolean(document.querySelector('[data-mute-rule-label-input="genre:horror"]'))`,
      "Settings muted rules rendered",
    );

    // Toggle Tamsyn Muir from Hide to Label
    await session.evaluate(`(() => {
      const labelBtn = document.querySelector('[data-mute-author-mode="tamsyn muir:label"]');
      labelBtn?.click();
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-mute-rule-label-input="author:tamsyn muir"]'))`,
      "Custom badge text input appears for Tamsyn Muir after switching to Label mode",
    );

    const pressedState = await session.evaluate<string | null>(
      `document.querySelector('[data-mute-author-mode="tamsyn muir:label"]')?.getAttribute('aria-pressed') ?? null`,
    );
    expect(pressedState).toBe("true");
    expect(
      submittedFormActions.some(
        (a) => a.action === "muteAuthor" && a.fields.mode === "label",
      ),
    ).toBe(true);

    // Edit badge text for Horror genre rule
    await session.evaluate(`(() => {
      const input = document.querySelector('[data-mute-rule-label-input="genre:horror"]');
      const form = input?.closest('form');
      if (input instanceof HTMLInputElement && form instanceof HTMLFormElement) {
        input.value = "October mood";
        input.dispatchEvent(new Event('input', { bubbles: true }));
        form.requestSubmit();
      }
    })()`);

    await waitForCondition(
      `document.querySelector('[data-mute-rule-label-input="genre:horror"]')?.value === "October mood"`,
      "Updated genre badge text persisted in Settings input",
    );
    expect(
      submittedFormActions.some(
        (a) =>
          a.action === "muteGenre" &&
          a.fields.mode === "label" &&
          a.fields.label_text === "October mood",
      ),
    ).toBe(true);
  });

  it("reconciles backend personal labels for omitted metadata and updates immediately on rule edits, mode switches, and removals", async () => {
    const discoverBook = makeBook(404, "This Is How You Lose the Time War", "Amal El-Mohtar", {
      genres: ["Science Fiction", "Romance"],
      series_name: null,
      series_label: null,
      matched_personal_labels: [
        {
          kind: "author",
          key: "max gladstone",
          name: "Max Gladstone",
          label: "Co-author pick",
        },
        {
          kind: "series",
          key: "the locked tomb",
          name: "The Locked Tomb",
          label: "Derived series",
        },
        {
          kind: "genre",
          key: "epistolary",
          name: "Epistolary",
          label: "Beyond 8th genre",
        },
      ],
    });
    const shortlistBook = makeBook(405, "Saved Hidden Match", "Amal El-Mohtar", {
      status: "saved",
      genres: ["Science Fiction"],
      series_name: null,
      series_label: null,
      matched_personal_labels: [
        {
          kind: "author",
          key: "max gladstone",
          name: "Max Gladstone",
          label: "Co-author pick",
        },
        {
          kind: "series",
          key: "the locked tomb",
          name: "The Locked Tomb",
          label: "Derived series",
        },
        {
          kind: "genre",
          key: "epistolary",
          name: "Epistolary",
          label: "Beyond 8th genre",
        },
      ],
    });

    await session.evaluate(`(() => {
      window.__mountReader({
        books: ${JSON.stringify([discoverBook, shortlistBook])},
        shortlistCount: 1,
        profile: {
          muted_authors: [{ key: "max gladstone", name: "Max Gladstone", mode: "label", label_text: "Co-author pick" }],
          muted_series: [{ key: "the locked tomb", name: "The Locked Tomb", mode: "label", label_text: "Derived series" }],
          muted_genres: [{ key: "epistolary", name: "Epistolary", mode: "label", label_text: "Beyond 8th genre" }],
        },
      }, "http://bookward.test/?view=discover");
    })()`);

    await waitForCondition(
      `document.querySelectorAll('[data-personal-rule-badges="404"] [data-personal-rule-badge]').length === 3`,
      "Discover card renders all 3 backend-matched personal rule badges",
    );
    const initialDiscoverBadges = await session.evaluate<string[]>(
      `Array.from(document.querySelectorAll('[data-personal-rule-badges="404"] [data-personal-rule-badge]')).map((el) => el.textContent?.trim() ?? '')`,
    );
    expect(initialDiscoverBadges).toEqual(["Co-author pick", "Derived series", "Beyond 8th genre"]);

    // Shortlist also renders all 3 backend-matched personal rule badges
    await session.evaluate(`window.__navigateTo("http://bookward.test/?view=saved")`);
    await waitForCondition(
      `document.querySelectorAll('[data-personal-rule-badges="405"] [data-personal-rule-badge]').length === 3`,
      "Shortlist card renders all 3 backend-matched personal rule badges",
    );

    // Go to Settings -> Preferences and edit genre text, toggle author to hide, and remove series rule
    await session.evaluate(`window.__navigateTo("http://bookward.test/?view=settings")`);
    await waitForCondition(
      `Array.from(document.querySelectorAll('button[role="tab"]')).some((el) => el.textContent?.trim() === 'Preferences')`,
      "Settings Preferences tab visible",
    );
    await session.evaluate(`(() => {
      const tab = Array.from(document.querySelectorAll('button[role="tab"]')).find(
        (el) => el.textContent?.trim() === 'Preferences',
      );
      tab?.click();
    })()`);

    await waitForCondition(
      `Boolean(document.querySelector('[data-mute-rule-label-input="genre:epistolary"]')) && Boolean(document.querySelector('[data-mute-author-mode="max gladstone:hide"]'))`,
      "Settings controls for all three rules rendered",
    );

    // 1) Edit Epistolary genre badge text
    await session.evaluate(`(() => {
      const input = document.querySelector('[data-mute-rule-label-input="genre:epistolary"]');
      const form = input?.closest('form');
      if (input instanceof HTMLInputElement && form instanceof HTMLFormElement) {
        input.value = "Letter format";
        input.dispatchEvent(new Event('input', { bubbles: true }));
        form.requestSubmit();
      }
    })()`);
    await waitForCondition(
      `document.querySelector('[data-mute-rule-label-input="genre:epistolary"]')?.value === "Letter format"`,
      "Updated genre badge text persisted",
    );

    // 2) Switch Max Gladstone author rule from label to hide
    await session.evaluate(`(() => {
      document.querySelector('[data-mute-author-mode="max gladstone:hide"]')?.click();
    })()`);
    await waitForCondition(
      `document.querySelector('[data-mute-author-mode="max gladstone:hide"]')?.getAttribute('aria-pressed') === 'true'`,
      "Author rule switched to hide mode",
    );

    // 3) Remove The Locked Tomb series rule
    await session.evaluate(`(() => {
      const removeBtn = Array.from(document.querySelectorAll('button')).find(
        (btn) => btn.getAttribute('aria-label')?.toLowerCase().includes('the locked tomb') &&
          (btn.getAttribute('aria-label')?.toLowerCase().includes('remove') || btn.getAttribute('aria-label')?.toLowerCase().includes('unmute')),
      );
      removeBtn?.click();
    })()`);
    await waitForCondition(
      `!document.querySelector('[data-mute-rule-label-input="series:the locked tomb"]')`,
      "Series rule removed from Settings",
    );

    // Navigate back to Shortlist: only the updated Epistolary badge remains
    await session.evaluate(`window.__navigateTo("http://bookward.test/?view=saved")`);
    await waitForCondition(
      `document.querySelectorAll('[data-personal-rule-badges="405"] [data-personal-rule-badge]').length === 1`,
      "Shortlist card immediately reflects edited, hidden, and removed rules",
    );
    const updatedShortlistBadges = await session.evaluate<string[]>(
      `Array.from(document.querySelectorAll('[data-personal-rule-badges="405"] [data-personal-rule-badge]')).map((el) => el.textContent?.trim() ?? '')`,
    );
    expect(updatedShortlistBadges).toEqual(["Letter format"]);
  });

  it("creates an optimistic label rule from the card menu without duplicating existing backend badges", async () => {
    const book = makeBook(506, "This Is How You Lose the Time War", "Susanna Clarke", {
      genres: ["Science Fiction"],
      matched_personal_labels: [
        {
          kind: "genre",
          key: "epistolary",
          name: "Epistolary",
          label: "Beyond 8th genre",
        },
      ],
    });

    await session.evaluate(`(() => {
      window.__mountReader({
        books: ${JSON.stringify([book])},
        profile: {
          muted_authors: [],
          muted_series: [],
          muted_genres: [{ key: "epistolary", name: "Epistolary", mode: "label", label_text: "Beyond 8th genre" }],
        },
      }, "http://bookward.test/?view=discover");
    })()`);

    await waitForCondition(
      `document.querySelectorAll('[data-personal-rule-badges="506"] [data-personal-rule-badge]').length === 1`,
      "Existing backend genre badge rendered",
    );

    await session.evaluate(`(() => {
      document.querySelector('button[aria-label="More options for This Is How You Lose the Time War"]')?.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-card-action="label-author"]'))`,
      "Label author menu item visible",
    );
    await session.evaluate(`(() => {
      document.querySelector('[data-card-action="label-author"]')?.click();
    })()`);
    await waitForCondition(
      `Boolean(document.querySelector('[data-card-label-rule-form="506"] input[name="label_text"]'))`,
      "Inline label form visible",
    );
    await session.evaluate(`(() => {
      const input = document.querySelector('[data-card-label-rule-form="506"] input[name="label_text"]');
      if (input instanceof HTMLInputElement) {
        input.value = "Primary author note";
        input.dispatchEvent(new Event('input', { bubbles: true }));
      }
      window.__flush();
      const form = input?.closest('form');
      if (form instanceof HTMLFormElement) {
        form.requestSubmit();
      }
    })()`);

    await waitForCondition(
      `Array.from(document.querySelectorAll('[data-personal-rule-badges="506"] [data-personal-rule-badge]')).some((el) => el.textContent?.trim() === 'Primary author note')`,
      "Both reconciled backend badge and new optimistic badge rendered",
    );
    const badges = await session.evaluate<string[]>(
      `Array.from(document.querySelectorAll('[data-personal-rule-badges="506"] [data-personal-rule-badge]')).map((el) => el.textContent?.trim() ?? '')`,
    );
    expect(badges).toEqual(["Beyond 8th genre", "Primary author note"]);
  });
});
