import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  CdpBrowserSession,
  compileSvelteClientBundle,
} from "../lib/components/svelte-dom-test-harness";

const TOGGLE_SCAN_JOB_ID = "11111111-1111-4111-8111-111111111111";
const GLOBAL_SYNC_JOB_ID = "22222222-2222-4222-8222-222222222222";

describe("deferred one_time web sources in +page.svelte", () => {
  let session: CdpBrowserSession;
  let jobPayloads: Record<string, Record<string, unknown>> = {};

  beforeAll(async () => {
    const bundle = await compileSvelteClientBundle({
      entryFile: "src/routes/__virtual_deferred_one_time_entry.svelte.ts",
      files: {
        "src/routes/__virtual_deferred_one_time_entry.svelte.ts": `
          import { flushSync, mount, unmount } from "svelte";
          import { page, setHarnessPage } from "$app/state";
          import ReaderPage from "./+page.svelte";

          const buildData = (overrides: Record<string, unknown> = {}) => ({
            user: {
              id: 1,
              username: "reader",
              display_name: "Reader",
              role: "admin",
              profile_id: "profile-deferred-1",
              must_change_password: false,
              auth_methods: ["password"],
            },
            restoreFenced: false,
            restoreFenceDetail: "",
            recommendation_run_id: "run-deferred-1",
            books: [],
            recommendations_has_more: false,
            recommendation_genres: [],
            decisions: [],
            decisions_has_more: false,
            decision_genres: [],
            history: [],
            readCount: 1,
            shortlistCount: 0,
            candidateCount: 2,
            acceptedCandidateCount: 1,
            priorDecisionCount: 0,
            preparation: { active: false, scanning: false, scoring: false },
            overviewJobs: {
              active: false,
              sync: false,
              source_ids: [],
              score: false,
              quality: false,
              metadata: false,
            },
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
                id: 41,
                name: "Deferred One-Time List",
                label: "Deferred One-Time List",
                url: "https://books.example/deferred-list.xml",
                kind: "web",
                lifecycle: "one_time",
                enabled: 1,
                is_default: 0,
                is_custom: true,
                last_scanned_at: "2026-04-12T10:30:00Z",
                last_attempted_at: "2026-04-12T10:30:00Z",
                last_status: "deferred:2",
                filters: { include_genres: ["Science Fiction"], exclude_genres: [] },
              },
              {
                id: 42,
                name: "Completed One-Time List",
                label: "Completed One-Time List",
                url: "https://books.example/completed-list.xml",
                kind: "web",
                lifecycle: "one_time",
                enabled: 1,
                is_default: 0,
                is_custom: true,
                last_scanned_at: "2026-04-12T10:30:00Z",
                last_attempted_at: "2026-04-12T10:30:00Z",
                last_status: "ok:3",
                filters: { include_genres: [], exclude_genres: [] },
              },
              {
                id: 43,
                name: "Paused Deferred One-Time",
                label: "Paused Deferred One-Time",
                url: "https://books.example/paused-deferred.xml",
                kind: "web",
                lifecycle: "one_time",
                enabled: 0,
                is_default: 0,
                is_custom: true,
                last_scanned_at: "2026-04-12T10:30:00Z",
                last_attempted_at: "2026-04-12T10:30:00Z",
                last_status: "deferred:1",
                filters: { include_genres: ["Fantasy"], exclude_genres: [] },
              },
              {
                id: 44,
                name: "Paused Completed One-Time",
                label: "Paused Completed One-Time",
                url: "https://books.example/paused-completed.xml",
                kind: "web",
                lifecycle: "one_time",
                enabled: 0,
                is_default: 0,
                is_custom: true,
                last_scanned_at: "2026-04-12T10:30:00Z",
                last_attempted_at: "2026-04-12T10:30:00Z",
                last_status: "ok:4",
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
              digest: {
                enabled: false,
                channels: [],
                day: 1,
                time: "08:00",
                timezone: "UTC",
                minimum_score: 80,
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

          const liveData = $state({ value: buildData() });
          let activeMount: Record<string, unknown> | null = null;

          function mountReader(overrides: Record<string, unknown> = {}) {
            const target = document.getElementById("app")!;
            if (activeMount) {
              unmount(activeMount);
              activeMount = null;
            }
            target.innerHTML = "";
            liveData.value = buildData(overrides);
            const href = "http://bookward.test/?view=sources";
            window.history.replaceState({}, "", href);
            setHarnessPage({
              url: new URL(href),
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
            __mountReader: mountReader,
            __flush: flushSync,
          });

          mountReader();
        `,
      },
    });

    session = await CdpBrowserSession.launch(
      { width: 1280, height: 900 },
      {
        onRequest: async (req) => {
          if (req.url.pathname.startsWith("/api/jobs/")) {
            const id = req.url.pathname.slice("/api/jobs/".length);
            const payload = jobPayloads[id];
            if (payload) {
              return { status: 200, body: JSON.stringify(payload) };
            }
            return { status: 404, body: JSON.stringify({ detail: "Not found" }) };
          }
          return { status: 200, body: JSON.stringify({}) };
        },
      },
    );

    await session.loadBundle(bundle);
  }, 45_000);

  afterAll(async () => {
    await session?.close();
  });

  it("shows scanning state during global sync for enabled deferred:* one_time web sources with last_scanned_at set", async () => {
    jobPayloads = {
      [GLOBAL_SYNC_JOB_ID]: {
        id: GLOBAL_SYNC_JOB_ID,
        kind: "sync",
        status: "running",
      },
    };

    const result = await session.evaluate<{
      deferredScanning: boolean;
      deferredRefreshDisabled: boolean;
      completedScanning: boolean;
      completedRefreshDisabled: boolean;
      pausedDeferredScanning: boolean;
    }>(`
      (async () => {
        window.__mockFormAction = async ({ action }) => {
          if (action.search === '?/runSync') {
            return {
              result: {
                type: 'success',
                status: 200,
                data: {
                  message: 'Source sync queued.',
                  pending: true,
                  job_id: '${GLOBAL_SYNC_JOB_ID}',
                },
              },
            };
          }
          return null;
        };

        window.__mountReader();
        for (let i = 0; i < 40 && !document.getElementById('sources-panel-tab-one_time'); i++) {
          await new Promise((r) => setTimeout(r, 15));
        }
        document.getElementById('sources-panel-tab-one_time').click();
        await new Promise((r) => setTimeout(r, 30));

        const syncBtn = document.querySelector('form[action="?/runSync"] button');
        syncBtn.click();
        for (let i = 0; i < 40; i++) {
          const cards = Array.from(document.querySelectorAll('#sources-active-panel article, #sources-active-panel li'));
          const deferredCard = cards.find((el) => (el.textContent ?? '').includes('Deferred One-Time List'));
          if (deferredCard && (deferredCard.textContent ?? '').includes('Scanning…')) break;
          await new Promise((r) => setTimeout(r, 20));
        }

        const findRow = (label) => {
          const heading = Array.from(document.querySelectorAll('#sources-active-panel h3')).find(
            (h) => (h.textContent ?? '').trim() === label,
          );
          return heading?.closest('li, article, div[data-source-id]') ?? heading?.parentElement?.parentElement?.parentElement ?? null;
        };

        const deferredRow = findRow('Deferred One-Time List');
        const completedRow = findRow('Completed One-Time List');
        const pausedRow = findRow('Paused Deferred One-Time');

        const deferredRefresh = deferredRow?.querySelector('form[action="?/refreshSource"] button');
        const completedRefresh = completedRow?.querySelector('form[action="?/refreshSource"] button');

        return {
          deferredScanning: Boolean(deferredRow?.textContent?.includes('Scanning…')),
          deferredRefreshDisabled: deferredRefresh?.getAttribute('aria-disabled') === 'true',
          completedScanning: Boolean(completedRow?.textContent?.includes('Scanning…')),
          completedRefreshDisabled: completedRefresh?.getAttribute('aria-disabled') === 'true',
          pausedDeferredScanning: Boolean(pausedRow?.textContent?.includes('Scanning…')),
        };
      })()
    `);

    expect(result).toEqual({
      deferredScanning: true,
      deferredRefreshDisabled: true,
      completedScanning: false,
      completedRefreshDisabled: false,
      pausedDeferredScanning: false,
    });
  });

  it("tracks the source scan job (not score-only) when re-enabling a paused deferred:* one_time web source", async () => {
    const COMPLETED_SCORE_JOB_ID = "33333333-3333-4333-8333-333333333333";
    jobPayloads = {
      [TOGGLE_SCAN_JOB_ID]: {
        id: TOGGLE_SCAN_JOB_ID,
        kind: "source:43",
        status: "running",
      },
      [COMPLETED_SCORE_JOB_ID]: {
        id: COMPLETED_SCORE_JOB_ID,
        kind: "score",
        status: "running",
      },
    };

    const result = await session.evaluate<{
      pausedRowScanningAfterToggle: boolean;
      pausedRowRefreshDisabledAfterToggle: boolean;
      completedRowScanningAfterToggle: boolean;
      otherDeferredRowScanning: boolean;
    }>(`
      (async () => {
        window.__mockFormAction = async ({ action, formData }) => {
          if (action.search === '?/toggleSource') {
            const id = Number(formData.get('id'));
            if (id === 43) {
              return {
                result: {
                  type: 'success',
                  status: 200,
                  data: {
                    message: 'Source enabled. Scan queued.',
                    pending: true,
                    job_id: '${TOGGLE_SCAN_JOB_ID}',
                    source_id: 43,
                    delta: {
                      sourceToggle: { id: 43, enabled: 1 },
                      sourceUpsert: {
                        id: 43,
                        name: 'Paused Deferred One-Time',
                        label: 'Paused Deferred One-Time',
                        url: 'https://books.example/paused-deferred.xml',
                        kind: 'web',
                        lifecycle: 'one_time',
                        enabled: 1,
                        is_default: 0,
                        is_custom: true,
                        last_scanned_at: '2026-04-12T10:30:00Z',
                        last_attempted_at: '2026-04-12T10:30:00Z',
                        last_status: 'deferred:1',
                        filters: { include_genres: ['Fantasy'], exclude_genres: [] },
                      },
                    },
                  },
                },
              };
            }
            if (id === 44) {
              return {
                result: {
                  type: 'success',
                  status: 200,
                  data: {
                    message: 'Source enabled. Re-scoring queued.',
                    pending: true,
                    job_id: '${COMPLETED_SCORE_JOB_ID}',
                    source_id: 44,
                    delta: {
                      sourceToggle: { id: 44, enabled: 1 },
                      sourceUpsert: {
                        id: 44,
                        name: 'Paused Completed One-Time',
                        label: 'Paused Completed One-Time',
                        url: 'https://books.example/paused-completed.xml',
                        kind: 'web',
                        lifecycle: 'one_time',
                        enabled: 1,
                        is_default: 0,
                        is_custom: true,
                        last_scanned_at: '2026-04-12T10:30:00Z',
                        last_attempted_at: '2026-04-12T10:30:00Z',
                        last_status: 'ok:4',
                        filters: { include_genres: [], exclude_genres: [] },
                      },
                    },
                  },
                },
              };
            }
          }
          return null;
        };

        window.__mountReader();
        for (let i = 0; i < 40 && !document.getElementById('sources-panel-tab-one_time'); i++) {
          await new Promise((r) => setTimeout(r, 15));
        }
        document.getElementById('sources-panel-tab-one_time').click();
        await new Promise((r) => setTimeout(r, 30));

        const findRow = (label) => {
          const heading = Array.from(document.querySelectorAll('#sources-active-panel h3')).find(
            (h) => (h.textContent ?? '').trim() === label,
          );
          return heading?.closest('li, article, div[data-source-id]') ?? heading?.parentElement?.parentElement?.parentElement ?? null;
        };

        const pausedRow = findRow('Paused Deferred One-Time');
        pausedRow?.querySelector('form[action="?/toggleSource"] button').click();

        for (let i = 0; i < 40; i++) {
          const updatedRow = findRow('Paused Deferred One-Time');
          if (updatedRow && (updatedRow.textContent ?? '').includes('Scanning…')) break;
          await new Promise((r) => setTimeout(r, 20));
        }

        const completedPausedRow = findRow('Paused Completed One-Time');
        completedPausedRow?.querySelector('form[action="?/toggleSource"] button').click();
        await new Promise((r) => setTimeout(r, 60));

        const updatedPausedRow = findRow('Paused Deferred One-Time');
        const updatedCompletedRow = findRow('Paused Completed One-Time');
        const otherDeferredRow = findRow('Deferred One-Time List');
        const pausedRefresh = updatedPausedRow?.querySelector('form[action="?/refreshSource"] button');

        return {
          pausedRowScanningAfterToggle: Boolean(updatedPausedRow?.textContent?.includes('Scanning…')),
          pausedRowRefreshDisabledAfterToggle: pausedRefresh?.getAttribute('aria-disabled') === 'true',
          completedRowScanningAfterToggle: Boolean(updatedCompletedRow?.textContent?.includes('Scanning…')),
          otherDeferredRowScanning: Boolean(otherDeferredRow?.textContent?.includes('Scanning…')),
        };
      })()
    `);

    expect(result).toEqual({
      pausedRowScanningAfterToggle: true,
      pausedRowRefreshDisabledAfterToggle: true,
      completedRowScanningAfterToggle: false,
      otherDeferredRowScanning: false,
    });
  });
});
