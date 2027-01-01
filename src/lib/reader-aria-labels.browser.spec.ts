import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import {
	CdpBrowserSession,
	compileSvelteClientBundle
} from './components/svelte-dom-test-harness';

type AuditedDomReport = {
	duplicateIds: string[];
	unlabeledConfigSections: string[];
	landmarkSelectors: Array<{
		selector: string;
		expectedRoles: string[];
		tag: string;
	}>;
	controls: Array<{
		selector: string;
		tag: string;
		type: string;
		nameAttr: string;
		visibleLabel: string;
		scopedAncestorSelector: string | null;
	}>;
};

describe('SettingsView and SourcesView ARIA landmarks, groups, articles, and unique control names', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/__virtual_reader_aria_entry.ts',
			files: {
				'src/lib/__virtual_ReaderAriaHost.svelte': `
					<script lang="ts">
						import SettingsView from './components/reader/SettingsView.svelte';
						import SourcesView from './components/reader/SourcesView.svelte';

						let activeSurface = $state<'settings' | 'sources' | null>(null);
						let settingsProps = $state<Record<string, unknown>>({});
						let sourcesProps = $state<Record<string, unknown>>({});

						(window as unknown as Record<string, unknown>).__mountSettings = (
							nextProps: Record<string, unknown>,
						) => {
							activeSurface = 'settings';
							settingsProps = nextProps;
						};

						(window as unknown as Record<string, unknown>).__mountSources = (
							nextProps: Record<string, unknown>,
						) => {
							activeSurface = 'sources';
							sourcesProps = nextProps;
						};
					</script>

					{#if activeSurface === 'settings'}
						<SettingsView
							data={settingsProps.data as never}
							profile={settingsProps.profile as never}
							history={settingsProps.history as never}
							backupStatus={settingsProps.backupStatus as never}
							catalogQuality={settingsProps.catalogQuality as never}
							hasLoadedCatalogQuality={true}
							historyHydrated={true}
							activeView="settings"
							sessionKey={{}}
							readingHistoryCacheKey={{}}
							profileHeaders={{}}
							librarrUrl={String(settingsProps.librarrUrl ?? 'http://librarr:5050')}
							librarrConnected={Boolean(settingsProps.librarrConnected ?? true)}
							configuredLibrarrMediaType="audiobook"
							optimisticLibrarr={() => {}}
							revealedApiToken={settingsProps.revealedApiToken as string | null}
							setPending={() => () => {}}
							isPending={() => false}
							go={() => {}}
							announceActionSuccess={() => {}}
							announceActionError={() => {}}
							onCatalogAuditCompleted={() => {}}
							motionDuration={() => 0}
							motionDelay={() => 0}
						/>
					{:else if activeSurface === 'sources'}
						<SourcesView
							data={sourcesProps.data as never}
							sources={sourcesProps.sources as never}
							profile={sourcesProps.profile as never}
							formState={sourcesProps.formState as never}
							activeView="sources"
							defaultSourceEnabled={true}
							activeSourceCount={3}
							sourceEnabled={(s) => Boolean(s.enabled)}
							optimisticDefaultToggle={() => ({})}
							optimisticSourceToggle={() => ({})}
							setPending={() => () => {}}
							withPending={() => {}}
							isPending={() => false}
							announceActionError={() => {}}
							onSourceEditSuccess={() => {}}
							motionDuration={() => 0}
							motionDelay={() => 0}
						/>
					{/if}
				`,
				'src/lib/__virtual_reader_aria_entry.ts': `
					import { flushSync, mount } from 'svelte';
					import Host from './__virtual_ReaderAriaHost.svelte';

					(window as unknown as Record<string, unknown>).__mockLlmModelsPayload = {
						providers: [
							{
								id: 'openai',
								name: 'OpenAI',
								api: 'https://api.openai.com/v1/chat/completions',
								npm: '@ai-sdk/openai',
								models: [
									{ id: 'gpt-4o-mini', name: 'GPT-4o mini' },
									{ id: 'gpt-4.1-mini', name: 'GPT-4.1 mini' },
								],
							},
							{
								id: 'anthropic',
								name: 'Anthropic',
								api: 'https://api.anthropic.com/v1/messages',
								npm: '@ai-sdk/anthropic',
								models: [{ id: 'claude-3-5-haiku', name: 'Claude 3.5 Haiku' }],
							},
						],
						models: [
							{ id: 'qwen2.5:7b', name: 'Qwen 2.5 7B' },
							{ id: 'llama3.2:8b', name: 'Llama 3.2 8B' },
							{ id: 'mistral:7b', name: 'Mistral 7B' },
							{ id: 'gemma2:9b', name: 'Gemma 2 9B' },
							{ id: 'phi4:14b', name: 'Phi-4 14B' },
							{ id: 'deepseek-r1:8b', name: 'DeepSeek R1 8B' },
						],
					};

					const origFetch = window.fetch.bind(window);
					window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
						const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
						if (url.includes('/api/llm/models')) {
							return new Response(
								JSON.stringify((window as unknown as Record<string, unknown>).__mockLlmModelsPayload),
								{ status: 200, headers: { 'content-type': 'application/json' } },
							);
						}
						return origFetch(input, init);
					};

					mount(Host, { target: document.getElementById('app')! });
					(window as unknown as Record<string, unknown>).__flush = flushSync;
				`
			}
		});
		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
	}, 60_000);

	afterAll(async () => {
		await session?.close();
	});

	function createExpandedProfile() {
		return {
			goodreads_url: 'https://www.goodreads.com/review/list_rss/12345',
			goodreads_rss_last_sync_at: '2026-11-01T12:00:00Z',
			goodreads_rss_last_status: 'ok',
			goodreads_rss_last_attempt_at: '2026-11-01T12:00:00Z',
			goodreads_rss_last_error: '',
			default_source_enabled: 1,
			librar_url: 'http://librarr:5050',
			librar_connected: 1,
			embedding_backend: 'openai-compatible',
			embedding_model: 'text-embedding-3-small',
			embedding_url: 'https://api.openai.com/v1',
			embedding_api_key_set: true,
			nyt_api_key_set: false,
			librarr_url: 'http://librarr:5050',
			librarr_api_key_set: true,
			librarr_media_type: 'audiobook',
			source_sync_interval_hours: 24,
			google_books_api_key_set: true,
			digest: {
				enabled: true,
				channels: ['discord', 'email'],
				day: 5,
				time: '14:00',
				timezone: 'America/Phoenix',
				minimum_score: 65,
				maximum_books: 5,
				only_new: true,
				app_url: 'https://bookward.example.com',
				discord_webhook_set: true,
				email_to: 'reader@example.com',
				email_from: 'bookward@example.com',
				smtp_host: 'smtp.example.com',
				smtp_port: 587,
				smtp_security: 'starttls',
				smtp_username_set: true,
				smtp_password_set: true,
				last_period: '2026-W44',
				last_delivery: {
					period: '2026-W44',
					status: 'failed',
					book_count: 3,
					delivered_at: '2026-11-01T14:00:00Z',
					error: 'SMTP timeout',
					deliveries: [
						{
							id: 91,
							channel: 'email',
							status: 'failed',
							book_count: 3,
							delivered_at: '2026-11-01T14:00:00Z',
							error: 'SMTP timeout',
							can_retry: true
						}
					]
				}
			},
			associations: {
				openlibrary_enabled: false,
				openlibrary_contact: '',
				librarything_enabled: false,
				librarything_api_key_set: false,
				google_books_api_key_set: true
			},
			llm_rerank: {
				enabled: true,
				mode: 'cloud',
				provider: 'openai',
				api_url: 'https://api.openai.com/v1/chat/completions',
				api_key_set: true,
				model: 'gpt-4o-mini'
			},
			api_tokens: [
				{
					id: 7,
					name: 'Home Assistant',
					token_prefix: 'bkw_live_abc',
					created_at: '2026-10-01T00:00:00Z',
					last_used_at: '2026-11-01T00:00:00Z',
					revoked_at: null
				}
			],
			unreadable_secrets: []
		};
	}

	async function collectDomAndVerifyAxTree(): Promise<{
		controlSummaries: Array<{
			selector: string;
			role: string;
			name: string;
			visibleLabel: string;
			scopedLandmarkName: string;
		}>;
		landmarkSummaries: Array<{ selector: string; tag: string; role: string; name: string }>;
	}> {
		const domReport = await session.evaluate<AuditedDomReport>(`
			(() => {
				const root = document.getElementById('app');
				const idCounts = new Map();
				for (const el of Array.from(root.querySelectorAll('[id]'))) {
					const id = el.getAttribute('id') ?? '';
					if (id) idCounts.set(id, (idCounts.get(id) ?? 0) + 1);
				}
				const duplicateIds = Array.from(idCounts.entries())
					.filter(([, count]) => count > 1)
					.map(([id]) => id);

				let seq = 0;
				for (const prev of Array.from(root.querySelectorAll('[data-ax-audit-id]'))) {
					prev.removeAttribute('data-ax-audit-id');
				}
				const mark = (el) => {
					let key = el.getAttribute('data-ax-audit-id');
					if (!key) {
						seq += 1;
						key = 'ax-node-' + seq;
						el.setAttribute('data-ax-audit-id', key);
					}
					return '[data-ax-audit-id="' + key + '"]';
				};

				const isHiddenFromAxTree = (el) =>
					Boolean(el.closest('[hidden], [inert], [aria-hidden="true"]'));

				const unlabeledConfigSections = [];
				for (const section of Array.from(root.querySelectorAll('section'))) {
					if (isHiddenFromAxTree(section)) continue;
					const hasLabel = section.hasAttribute('aria-label') || section.hasAttribute('aria-labelledby');
					if (!hasLabel) {
						const directControls = Array.from(
							section.querySelectorAll('input:not([type="hidden"]), select, textarea, [role="switch"]'),
						).filter((ctrl) => {
							if (isHiddenFromAxTree(ctrl)) return false;
							const nearestNamed = ctrl.closest(
								'section[aria-label], section[aria-labelledby], form[aria-label], form[aria-labelledby], [role="group"][aria-label], [role="group"][aria-labelledby], article[aria-label], article[aria-labelledby]',
							);
							return !nearestNamed || !section.contains(nearestNamed);
						});
						if (directControls.length > 0) {
							unlabeledConfigSections.push(section.className || 'section');
						}
					}
				}

				const landmarkSelectors = [];
				for (const el of Array.from(
					root.querySelectorAll(
						'section[aria-label], section[aria-labelledby], form, [role="group"], article',
					),
				)) {
					if (isHiddenFromAxTree(el)) continue;
					const tag = el.tagName.toLowerCase();
					const expectedRoles =
						tag === 'section'
							? ['region']
							: tag === 'form'
								? ['form']
								: tag === 'article'
									? ['article']
									: ['group'];
					landmarkSelectors.push({
						selector: mark(el),
						expectedRoles,
						tag,
					});
				}

				const visibleLabelOf = (ctrl) => {
					const stripHiddenAndControls = (labelEl) => {
						const clone = labelEl.cloneNode(true);
						for (const hidden of Array.from(
							clone.querySelectorAll('.sr-only, [aria-hidden="true"], input, select, textarea, button, [role="switch"]'),
						)) {
							hidden.remove();
						}
						return (clone.textContent ?? '').replace(/\\s+/g, ' ').trim();
					};

					const ariaLabelledBy = ctrl.getAttribute('aria-labelledby');
					if (ariaLabelledBy) {
						const parts = ariaLabelledBy
							.split(/\\s+/)
							.filter(Boolean)
							.map((id) => document.getElementById(id))
							.filter(Boolean)
							.map((el) => stripHiddenAndControls(el))
							.filter(Boolean);
						if (parts.length > 0) return parts.join(' ');
					}
					const ctrlId = ctrl.getAttribute('id');
					if (ctrlId) {
						const explicit = root.querySelector('label[for="' + CSS.escape(ctrlId) + '"]');
						if (explicit) return stripHiddenAndControls(explicit);
					}
					const wrapping = ctrl.closest('label');
					if (wrapping) return stripHiddenAndControls(wrapping);
					return '';
				};

				const controls = Array.from(
					root.querySelectorAll('input:not([type="hidden"]), select, textarea, [role="switch"]'),
				)
					.filter((ctrl) => !isHiddenFromAxTree(ctrl))
					.map((ctrl) => {
					const scopedAncestor = ctrl.closest(
						'article[aria-label], article[aria-labelledby], [role="group"][aria-label], [role="group"][aria-labelledby], form[aria-label], form[aria-labelledby], section[aria-label], section[aria-labelledby]',
					);
					return {
						selector: mark(ctrl),
						tag: ctrl.tagName.toLowerCase(),
						type: ctrl.getAttribute('type') ?? '',
						nameAttr: ctrl.getAttribute('name') ?? '',
						visibleLabel: visibleLabelOf(ctrl),
						scopedAncestorSelector: scopedAncestor ? mark(scopedAncestor) : null,
					};
				});

				return {
					duplicateIds,
					unlabeledConfigSections,
					landmarkSelectors,
					controls,
				};
			})()
		`);

		expect(domReport.duplicateIds).toEqual([]);
		expect(domReport.unlabeledConfigSections).toEqual([]);

		const landmarkSummaries: Array<{ selector: string; tag: string; role: string; name: string }> =
			[];
		const landmarkNameBySelector = new Map<string, string>();
		for (const lm of domReport.landmarkSelectors) {
			const summary = await session.getAxSummary(lm.selector);
			expect(lm.expectedRoles, `Unexpected role for ${lm.tag} (${lm.selector})`).toContain(
				summary.role
			);
			expect(
				summary.name.trim().length,
				`Expected non-empty accessible name on <${lm.tag}> (${lm.selector})`
			).toBeGreaterThan(0);
			landmarkSummaries.push({
				selector: lm.selector,
				tag: lm.tag,
				role: summary.role,
				name: summary.name
			});
			landmarkNameBySelector.set(lm.selector, summary.name);
		}

		const controlSummaries: Array<{
			selector: string;
			role: string;
			name: string;
			visibleLabel: string;
			scopedLandmarkName: string;
		}> = [];

		for (const ctrl of domReport.controls) {
			expect(
				ctrl.scopedAncestorSelector,
				`Unscoped control ${ctrl.tag}[name="${ctrl.nameAttr}"] (${ctrl.visibleLabel})`
			).not.toBeNull();
			const scopedLandmarkName = landmarkNameBySelector.get(ctrl.scopedAncestorSelector!) ?? '';
			expect(
				scopedLandmarkName.trim().length,
				`Expected named landmark/group ancestor for ${ctrl.tag}[name="${ctrl.nameAttr}"]`
			).toBeGreaterThan(0);

			const summary = await session.getAxSummary(ctrl.selector);
			expect(
				summary.name.trim().length,
				`Expected non-empty AX name for ${ctrl.tag}[name="${ctrl.nameAttr}"]`
			).toBeGreaterThan(0);

			if (ctrl.visibleLabel) {
				expect(
					summary.name.startsWith(ctrl.visibleLabel),
					`WCAG 2.5.3 Label in Name violation: AX name "${summary.name}" must start with visible label "${ctrl.visibleLabel}"`
				).toBe(true);
			}

			controlSummaries.push({
				selector: ctrl.selector,
				role: summary.role,
				name: summary.name,
				visibleLabel: ctrl.visibleLabel,
				scopedLandmarkName
			});
		}

		const seenNames = new Map<string, number>();
		for (const ctrl of controlSummaries) {
			seenNames.set(ctrl.name, (seenNames.get(ctrl.name) ?? 0) + 1);
		}
		const duplicateControlNames = Array.from(seenNames.entries())
			.filter(([, count]) => count > 1)
			.map(([name, count]) => `${name} (${count}x)`);
		expect(duplicateControlNames).toEqual([]);

		return { controlSummaries, landmarkSummaries };
	}

	it('exposes named landmarks, sub-panel groups, and unique Label-in-Name control names across expanded SettingsView (cloud models.dev and local Ollama modes)', async () => {
		const profile = createExpandedProfile();
		await session.evaluate(`
			(() => {
				window.__mountSettings({
					data: {
						user: {
							user_id: 'u-1',
							profile_id: 'prof-1',
							username: 'reader',
							display_name: 'Reader',
							role: 'admin',
						},
					},
					profile: ${JSON.stringify(profile)},
					history: [
						{
							id: 501,
							title: 'The Left Hand of Darkness',
							author: 'Ursula K. Le Guin',
							rating: 5,
							read_at: '2026-10-12',
							source: 'manual',
							created_at: '2026-10-12T00:00:00Z',
							rank_score: 94,
							algorithm_score: 94,
							algorithm_explanation: [],
							metadata_confidence: 0.98,
						},
					],
					backupStatus: {
						enabled: true,
						interval_hours: 24,
						retention_count: 14,
						recovery_hold: true,
						recovery_hold_at: '2026-11-01T00:00:00Z',
						last_success_at: '2026-11-01T08:00:00Z',
						last_error: null,
						next_backup_at: null,
						evidence_rotation_enabled: false,
						retention_enabled: true,
						backups: [
							{
								id: 'snap-1',
								filename: 'snap-1.db',
								created_at: '2026-11-01T08:00:00Z',
								size_bytes: 512000,
								trigger: 'manual',
								read_count: 14,
								shortlist_count: 3,
								source_count: 2,
							},
						],
					},
					catalogQuality: {
						statuses: [{ quality_status: 'accepted', count: 42 }],
						identifiers: { total: 42, with_isbn13: 40, with_catalog_match: 41 },
						flags: {},
						version: 'v1',
						audit: {
							status: 'failed',
							active: false,
							mode: 'incremental',
							last_mode: 'incremental',
							batch_size: 50,
							subbatch_size: 10,
							remaining: 5,
							progress: 0.8,
							started_at: '2026-11-01T09:00:00Z',
							completed_at: null,
							job_id: 'job-audit-1',
							last_error: 'Upstream timeout',
							can_retry: true,
						},
					},
					librarrUrl: 'http://librarr:5050',
					librarrConnected: true,
					revealedApiToken: 'bkw_live_secret_token',
				});
				window.__flush();
				// Reveal every tab's sections so one audit covers all of Settings
				for (const el of document.querySelectorAll('#settings-active-panel [hidden]')) el.hidden = false;
				// Open API token revoke details and click "Load models.dev catalog"
				for (const details of Array.from(document.querySelectorAll('#app details'))) {
					details.open = true;
				}
				const loadCatalogBtn = Array.from(document.querySelectorAll('#app button')).find((b) =>
					(b.textContent ?? '').includes('Load models.dev catalog'),
				);
				loadCatalogBtn?.click();
			})()
		`);

		// Wait for async fetch('/api/llm/models') resolution
		await session.evaluate(`new Promise((r) => setTimeout(r, 30))`);
		await session.evaluate(`window.__flush()`);

		const cloudAudit = await collectDomAndVerifyAxTree();
		const cloudControlNames = cloudAudit.controlSummaries.map((c) => c.name);
		const cloudGroupNames = cloudAudit.landmarkSummaries
			.filter((l) => l.role === 'group')
			.map((l) => l.name);
		const cloudRegionNames = cloudAudit.landmarkSummaries
			.filter((l) => l.role === 'region')
			.map((l) => l.name);

		expect(cloudGroupNames).toEqual([
			'models.dev selector',
			'Discord',
			'Email',
			'Webhook',
			'Snooze length',
			'New genre rule mode',
			'Content warning display mode'
		]);
		expect(cloudRegionNames).toEqual(
			expect.arrayContaining([
				'Backup & recovery',
				'How Bookward matches books',
				'Google Books API',
				'Catalog audit',
				'API access',
				'Weekly digest',
				'Schedule',
				'Delivery',
				'Recent reads'
			])
		);

		// Verify disambiguated API keys, Providers, Catalog model, and Model ID
		expect(cloudControlNames).toEqual(
			expect.arrayContaining([
				'API key for Librarr',
				'API key for embeddings',
				'API key for Google Books',
				'API key for LLM reranker',
				'Provider for embeddings',
				'Provider for LLM reranker',
				'Model for embeddings',
				'Catalog model',
				'Model ID'
			])
		);

		// Preserve [aria-label="Recent reads"] CSS selector contract for reading-history-delete.ts
		const hasRecentReadsAriaLabel = await session.evaluate<boolean>(
			`Boolean(document.querySelector('#app [aria-label="Recent reads"]'))`
		);
		expect(hasRecentReadsAriaLabel).toBe(true);

		// Switch LLM reranker to Ollama mode and load >5 installed models to test local discovery group
		await session.evaluate(`
			(() => {
				const modeSelect = document.querySelector('#app select[name="mode"]');
				if (modeSelect) {
					modeSelect.value = 'ollama';
					modeSelect.dispatchEvent(new Event('change', { bubbles: true }));
				}
				window.__flush();
				const discoverBtn = Array.from(document.querySelectorAll('#app button')).find((b) =>
					(b.textContent ?? '').includes('Load installed models'),
				);
				discoverBtn?.click();
			})()
		`);
		await session.evaluate(`new Promise((r) => setTimeout(r, 30))`);
		await session.evaluate(`window.__flush()`);

		const ollamaAudit = await collectDomAndVerifyAxTree();
		const ollamaGroupNames = ollamaAudit.landmarkSummaries
			.filter((l) => l.role === 'group')
			.map((l) => l.name);
		const ollamaControlNames = ollamaAudit.controlSummaries.map((c) => c.name);

		expect(ollamaGroupNames).toEqual([
			'Installed Ollama models',
			'Discord',
			'Email',
			'Webhook',
			'Snooze length',
			'New genre rule mode',
			'Content warning display mode'
		]);
		expect(ollamaControlNames).toEqual(
			expect.arrayContaining([
				'Filter discovered models',
				'Available models',
				'Model ID',
				'API key (optional) for LLM reranker'
			])
		);
	});

	it('exposes Available sources section, named feed articles, and unique Label-in-Name control names across all SourcesView panels and import modes', async () => {
		const profile = createExpandedProfile();
		const sources = [
			{
				id: 101,
				label: 'Tor.com',
				url: 'https://www.reactor-mag.com/feed/',
				kind: 'web',
				lifecycle: 'permanent',
				is_custom: true,
				enabled: 1,
				last_scanned_at: '2026-11-01T10:00:00Z',
				last_status: 'ok',
				filters: { include_genres: ['science fiction'], exclude_genres: ['romance'] }
			},
			{
				id: 102,
				label: 'NPR Books',
				url: 'https://feeds.npr.org/1032/rss.xml',
				kind: 'web',
				lifecycle: 'permanent',
				is_custom: true,
				enabled: 1,
				last_scanned_at: '2026-11-01T10:05:00Z',
				last_status: 'ok',
				filters: { include_genres: [], exclude_genres: [] }
			},
			{
				id: 201,
				label: 'Hugo Finalists 2026',
				url: 'https://example.com/hugo-2026',
				kind: 'web',
				lifecycle: 'one_time',
				is_custom: true,
				enabled: 1,
				last_scanned_at: '2026-11-01T10:10:00Z',
				last_status: 'ok',
				filters: { include_genres: ['fantasy'], exclude_genres: [] }
			},
			{
				id: 202,
				label: 'Nebula Reading List',
				url: 'https://example.com/nebula-2026',
				kind: 'web',
				lifecycle: 'one_time',
				is_custom: true,
				enabled: 1,
				last_scanned_at: '2026-11-01T10:12:00Z',
				last_status: 'ok',
				filters: { include_genres: [], exclude_genres: ['horror'] }
			},
			{
				id: 301,
				label: 'Book Club Picks',
				url: '',
				kind: 'pasted',
				lifecycle: 'one_time',
				is_custom: true,
				enabled: 1,
				last_scanned_at: '2026-11-01T10:15:00Z',
				last_status: 'ok',
				filters: { include_genres: [], exclude_genres: [] }
			},
			{
				id: 302,
				label: 'Summer Reading Stack',
				url: '',
				kind: 'pasted',
				lifecycle: 'one_time',
				is_custom: true,
				enabled: 1,
				last_scanned_at: '2026-11-01T10:20:00Z',
				last_status: 'ok',
				filters: { include_genres: [], exclude_genres: [] }
			}
		];

		await session.evaluate(`
			(() => {
				window.__mountSources({
					data: {
						user: {
							user_id: 'u-1',
							profile_id: 'prof-1',
							username: 'reader',
							display_name: 'Reader',
							role: 'admin',
						},
					},
					sources: ${JSON.stringify(sources)},
					profile: ${JSON.stringify(profile)},
					formState: null,
				});
				window.__flush();
				for (const details of Array.from(document.querySelectorAll('#app details'))) {
					details.open = true;
				}
			})()
		`);
		await session.evaluate(`window.__flush()`);

		// 1. Permanent panel (default): Available sources + Bookward demo books + Tor.com + NPR Books + Automatic feed refresh
		const permanentAudit = await collectDomAndVerifyAxTree();
		expect(
			permanentAudit.landmarkSummaries.filter((l) => l.role === 'region').map((l) => l.name)
		).toContain('Available sources');
		expect(
			permanentAudit.landmarkSummaries.filter((l) => l.role === 'article').map((l) => l.name)
		).toEqual(['Bookward demo books', 'NPR Books', 'Tor.com']);
		expect(permanentAudit.controlSummaries.map((c) => c.name)).toEqual(
			expect.arrayContaining([
				'Name for Tor.com',
				'Public URL for Tor.com',
				'Include genres for Tor.com',
				'Exclude genres for Tor.com',
				'Name for NPR Books',
				'Public URL for NPR Books',
				'Include genres for NPR Books',
				'Exclude genres for NPR Books',
				'Refresh cadence'
			])
		);

		// 2. One-time panel
		await session.evaluate(`
			(() => {
				document.getElementById('sources-panel-tab-one_time')?.click();
				window.__flush();
				for (const details of Array.from(document.querySelectorAll('#app details'))) {
					details.open = true;
				}
				window.__flush();
			})()
		`);
		const oneTimeAudit = await collectDomAndVerifyAxTree();
		expect(
			oneTimeAudit.landmarkSummaries.filter((l) => l.role === 'region').map((l) => l.name)
		).toContain('Available sources');
		expect(
			oneTimeAudit.landmarkSummaries.filter((l) => l.role === 'article').map((l) => l.name)
		).toEqual(['Hugo Finalists 2026', 'Nebula Reading List']);

		// 3. Pasted lists panel
		await session.evaluate(`
			(() => {
				document.getElementById('sources-panel-tab-pasted')?.click();
				window.__flush();
				for (const details of Array.from(document.querySelectorAll('#app details'))) {
					details.open = true;
				}
				window.__flush();
			})()
		`);
		const pastedAudit = await collectDomAndVerifyAxTree();
		expect(
			pastedAudit.landmarkSummaries.filter((l) => l.role === 'region').map((l) => l.name)
		).toContain('Available sources');
		expect(
			pastedAudit.landmarkSummaries.filter((l) => l.role === 'article').map((l) => l.name)
		).toEqual(['Book Club Picks', 'Summer Reading Stack']);
		expect(pastedAudit.controlSummaries.map((c) => c.name)).toEqual(
			expect.arrayContaining([
				'Name for Book Club Picks',
				'Books to add to Book Club Picks',
				'Include genres for Book Club Picks',
				'Exclude genres for Book Club Picks',
				'Name for Summer Reading Stack',
				'Books to add to Summer Reading Stack',
				'Include genres for Summer Reading Stack',
				'Exclude genres for Summer Reading Stack'
			])
		);

		// 4. Import panel across all 4 modes: paste, check, url, opml
		await session.evaluate(`
			(() => {
				document.getElementById('sources-panel-tab-import')?.click();
				window.__flush();
			})()
		`);

		const importControlsByMode = new Map<string, string[]>();
		let checkBatchControls: string[] = [];
		for (const mode of ['paste', 'check', 'url', 'opml'] as const) {
			await session.evaluate(`
				(() => {
					document.getElementById('import-mode-tab-${mode}')?.click();
					window.__flush();
					for (const details of Array.from(document.querySelectorAll('#app details'))) {
						details.open = true;
					}
					window.__flush();
				})()
			`);
			const modeAudit = await collectDomAndVerifyAxTree();
			importControlsByMode.set(
				mode,
				modeAudit.controlSummaries.map((c) => c.name)
			);
			if (mode === 'check') {
				await session.evaluate(`
					(() => {
						document.querySelector('[data-check-mode="batch"]')?.click();
						window.__flush();
					})()
				`);
				const batchAudit = await collectDomAndVerifyAxTree();
				checkBatchControls = batchAudit.controlSummaries.map((c) => c.name);
				expect(checkBatchControls).toEqual(
					expect.arrayContaining([
						'Destination',
						'Format',
						'Shelf location',
						'Acquisition source',
						'Personal tags',
						'Owned copy',
						'ISBNs to stage'
					])
				);
			}
		}

		expect(importControlsByMode.get('url')).toEqual([
			'Name (optional) for new source',
			'Public URL for new source',
			'Source type for new source',
			'Include genres for new source',
			'Exclude genres for new source'
		]);
		expect(importControlsByMode.get('opml')).toEqual([
			'OPML or XML file',
			'Source type for OPML import',
			'Include genres for OPML import',
			'Exclude genres for OPML import',
			'Override embedded Bookward feed settings (paused state, source type, and genre filters) with the form defaults above.'
		]);

		// Even if all controls across Permanent, One-time, Pasted, and all 4 Import modes are pooled together,
		// every single field accessible name is globally distinct!
		const allSourcesControlNames = [
			...permanentAudit.controlSummaries.map((c) => c.name),
			...oneTimeAudit.controlSummaries.map((c) => c.name),
			...pastedAudit.controlSummaries.map((c) => c.name),
			...(importControlsByMode.get('paste') ?? []),
			...(importControlsByMode.get('check') ?? []),
			...checkBatchControls,
			...(importControlsByMode.get('url') ?? []),
			...(importControlsByMode.get('opml') ?? [])
		].filter((name) => name !== 'Refresh cadence' && name !== 'Search sources'); // These shared controls recur in snapshots across panels.
		expect(new Set(allSourcesControlNames).size).toBe(allSourcesControlNames.length);
	});
});
