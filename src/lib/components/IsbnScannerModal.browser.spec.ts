import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import {
	CdpBrowserSession,
	compileSvelteClientBundle,
} from './svelte-dom-test-harness';

describe('Check a book native ISBN barcode scanner in Chromium', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/__isbn_scanner_browser_entry.ts',
			includeTailwindAndLayoutCss: true,
			files: {
				'src/lib/components/__IsbnScannerHarness.svelte': `
					<script lang="ts">
						import SourcesView from '#lib/components/reader/SourcesView.svelte';
						import type {
							FormState,
							PageProfile,
							PageSource,
							ReaderPageData,
						} from '#lib/components/reader/types.js';

						const profile: PageProfile = {
							goodreads_url: '',
							goodreads_rss_last_sync_at: '',
							goodreads_rss_last_status: '',
							goodreads_rss_last_attempt_at: '',
							goodreads_rss_last_error: '',
							default_source_enabled: 1,
							default_source_id: 1,
							librar_url: '',
							librar_connected: 0,
							embedding_backend: 'local',
							embedding_model: 'local-hash-v1',
							embedding_url: '',
							embedding_api_key_set: false,
							nyt_api_key_set: false,
							librarr_url: '',
							librarr_api_key_set: false,
							librarr_media_type: 'ebook',
							source_sync_interval_hours: 24,
							digest: {
								enabled: false,
								channels: [],
								day: 5,
								time: '14:00',
								timezone: 'UTC',
								minimum_score: 60,
								maximum_books: 5,
								only_new: true,
								app_url: '',
								discord_webhook_set: false,
								email_to: '',
								email_from: '',
								smtp_host: '',
								smtp_port: 587,
								smtp_security: 'starttls',
								smtp_username_set: false,
								smtp_password_set: false,
								last_period: '',
								last_delivery: null,
							},
							llm_rerank: {
								enabled: false,
								mode: '',
								provider: '',
								api_url: '',
								api_key_set: false,
								model: '',
								last_status: '',
								last_error: '',
								last_attempt_at: '',
								last_success_at: '',
								cooldown_until: '',
							},
							api_tokens: [],
							unreadable_secrets: [],
						};

						const sources: PageSource[] = [];
						let formState = $state<FormState>(null);
						let mountKey = $state(0);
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

						const data = {
							user: {
								user_id: 'user-1',
								profile_id: 'profile-1',
								username: 'reader',
								display_name: 'Reader',
								role: 'admin',
							},
							books: [],
							decisions: [],
							history: [],
							readCount: 4,
							sources,
							profile,
							initialBookCheckSearch: {
								query: '',
								results: [],
								attempted: false,
								error: '',
							},
						} as unknown as ReaderPageData;

						const submittedQueries: string[] = [];
						(window as any).__submittedQueries = submittedQueries;
						(window as any).__remountHarness = () => {
							submittedQueries.length = 0;
							formState = null;
							mountKey += 1;
						};

						(window as any).__mockFormAction = async ({
							action,
							formData,
						}: {
							action: URL;
							formData: FormData;
						}) => {
							if (action.search.includes('/searchBook')) {
								const q = String(formData.get('q') ?? '');
								submittedQueries.push(q);
								formState = {
									message: 'Found 1 book.',
									bookSearch: {
										query: q,
										results: [
											{
												title: 'Dune',
												author: 'Frank Herbert',
												description: 'Desert planet Arrakis.',
												cover_url: '',
												genres: ['Science Fiction'],
												release_date: '1965-01-01',
												date_kind: 'year',
												publish_year: 1965,
												isbn13: '9780441172719',
												isbn10: '0441172717',
												provider: 'openlibrary',
												provider_id: '/works/OL893415W',
												library_status: null,
												library_rating: null,
												candidate_id: null,
											},
										],
									},
								};
							}
							return { result: { type: 'success', status: 200, data: { message: 'OK' } } };
						};

						function setPending(key: string) {
							return () => {
								withPending(key, true);
								return async ({ update }: { update: (opts?: unknown) => Promise<void> }) => {
									await update({ reset: false, navigate: false, invalidateAll: false });
									withPending(key, false);
								};
							};
						}
					</script>

					<main class="mx-auto max-w-4xl p-6">
						{#key mountKey}
							<SourcesView
								{data}
								{sources}
								{profile}
								{formState}
								activeView="sources"
								defaultSourceEnabled={true}
								activeSourceCount={1}
								sourceEnabled={(source) => Boolean(source.enabled)}
								optimisticDefaultToggle={() => ({ commit: () => {}, rollback: () => {} })}
								optimisticSourceToggle={() => ({ commit: () => {}, rollback: () => {} })}
								{setPending}
								{withPending}
								{isPending}
								announceActionError={() => {}}
								onSourceEditSuccess={() => {}}
								motionDuration={() => 0}
								motionDelay={() => 0}
							/>
						{/key}
					</main>
				`,
				'src/lib/components/__isbn_scanner_browser_entry.ts': `
					import '../../routes/layout.css';
					import { mount } from 'svelte';
					import Harness from './__IsbnScannerHarness.svelte';

					mount(Harness, {
						target: document.getElementById('app')!,
					});
				`,
			},
		});

		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
	});

	afterAll(async () => {
		await session?.close();
	});

	it('hides Scan ISBN when BarcodeDetector ean_13 support is missing', async () => {
		const hasButton = await session.evaluate<boolean>(`(async () => {
			Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true });
			Object.defineProperty(window, 'BarcodeDetector', {
				configurable: true,
				writable: true,
				value: class {
					static async getSupportedFormats() { return ['qr_code']; }
					async detect() { return []; }
				},
			});
			Object.defineProperty(navigator, 'mediaDevices', {
				configurable: true,
				value: { getUserMedia: async () => new MediaStream() },
			});
			window.__remountHarness();
			await new Promise((r) => setTimeout(r, 100));
			return Array.from(document.querySelectorAll('button')).some((b) => b.textContent?.includes('Scan ISBN'));
		})()`);

		expect(hasButton).toBe(false);
	});

	it('ignores non-ISBN EAN-13 with accessible status announcement, then accepts valid ISBN-13, stops tracks, closes modal, and submits search', async () => {
		const result = await session.evaluate<{
			hasScanButton: boolean;
			nonIsbnAnnounced: boolean;
			dialogClosed: boolean;
			stoppedTracks: number;
			inputValue: string;
			submittedQueries: string[];
			usedRearCamera: boolean;
		}>(`(async () => {
			let stoppedTracks = 0;
			let detectCalls = 0;
			let capturedConstraints = null;
			const fakeTrack = { stop() { stoppedTracks += 1; } };
			const fakeStream = new MediaStream();
			fakeStream.getTracks = () => [fakeTrack];

			Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true });
			Object.defineProperty(HTMLMediaElement.prototype, 'readyState', {
				configurable: true,
				get() { return 4; },
			});
			HTMLMediaElement.prototype.play = async function () {};
			HTMLMediaElement.prototype.pause = function () {};

			Object.defineProperty(window, 'BarcodeDetector', {
				configurable: true,
				writable: true,
				value: class {
					static async getSupportedFormats() { return ['ean_13']; }
					async detect() {
						detectCalls += 1;
						if (detectCalls === 1) {
							// Valid EAN-13 checksum, non-ISBN retail prefix
							return [{ rawValue: '4006381333931', format: 'ean_13' }];
						}
						if (detectCalls >= 3) {
							return [{ rawValue: '9780441172719', format: 'ean_13' }];
						}
						return [];
					}
				},
			});
			Object.defineProperty(navigator, 'mediaDevices', {
				configurable: true,
				value: {
					getUserMedia: async (constraints) => {
						capturedConstraints = constraints;
						return fakeStream;
					},
				},
			});

			window.__remountHarness();
			await new Promise((r) => setTimeout(r, 100));

			const scanButton = Array.from(document.querySelectorAll('button')).find((b) => b.textContent?.includes('Scan ISBN'));
			const hasScanButton = Boolean(scanButton);
			scanButton?.click();

			// Wait for first non-ISBN scan tick and check StatusRegion announcement
			await new Promise((r) => setTimeout(r, 260));
			const dialog = document.getElementById('isbn-scanner-dialog');
			const statusText = dialog?.querySelector('[role="status"]')?.textContent ?? '';
			const nonIsbnAnnounced = statusText.includes('not a book ISBN');

			// Wait for valid ISBN-13 scan tick + form submission
			await new Promise((r) => setTimeout(r, 550));
			const dialogClosed = !document.getElementById('isbn-scanner-dialog');
			const input = document.querySelector('input[name="q"]');
			const inputValue = input ? input.value : '';

			return {
				hasScanButton,
				nonIsbnAnnounced,
				dialogClosed,
				stoppedTracks,
				inputValue,
				submittedQueries: [...window.__submittedQueries],
				usedRearCamera: capturedConstraints?.video?.facingMode?.ideal === 'environment',
			};
		})()`);

		expect(result.hasScanButton).toBe(true);
		expect(result.usedRearCamera).toBe(true);
		expect(result.nonIsbnAnnounced).toBe(true);
		expect(result.dialogClosed).toBe(true);
		expect(result.stoppedTracks).toBeGreaterThanOrEqual(1);
		expect(result.inputValue).toBe('9780441172719');
		expect(result.submittedQueries).toEqual(['9780441172719']);
	});

	it('shows actionable message on camera denial, leaks zero tracks, and focuses the ISBN input on close', async () => {
		const result = await session.evaluate<{
			alertText: string;
			dialogClosed: boolean;
			activeTag: string;
			activeName: string;
		}>(`(async () => {
			Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true });
			Object.defineProperty(window, 'BarcodeDetector', {
				configurable: true,
				writable: true,
				value: class {
					static async getSupportedFormats() { return ['ean_13']; }
					async detect() { return []; }
				},
			});
			Object.defineProperty(navigator, 'mediaDevices', {
				configurable: true,
				value: {
					getUserMedia: async () => {
						const err = new Error('Permission denied');
						err.name = 'NotAllowedError';
						throw err;
					},
				},
			});

			window.__remountHarness();
			await new Promise((r) => setTimeout(r, 100));

			const scanButton = Array.from(document.querySelectorAll('button')).find((b) => b.textContent?.includes('Scan ISBN'));
			scanButton?.click();
			await new Promise((r) => setTimeout(r, 120));

			const dialog = document.getElementById('isbn-scanner-dialog');
			const alertText = dialog?.querySelector('[role="alert"]')?.textContent ?? '';
			const manualBtn = Array.from(dialog?.querySelectorAll('button') ?? []).find((b) => b.textContent?.includes('Type ISBN manually'));
			manualBtn?.click();
			await new Promise((r) => setTimeout(r, 120));

			return {
				alertText,
				dialogClosed: !document.getElementById('isbn-scanner-dialog'),
				activeTag: document.activeElement?.tagName ?? '',
				activeName: document.activeElement?.getAttribute('name') ?? '',
			};
		})()`);

		expect(result.alertText).toMatch(/camera access was denied/i);
		expect(result.dialogClosed).toBe(true);
		expect(result.activeTag).toBe('INPUT');
		expect(result.activeName).toBe('q');
	});

	it('shows actionable messages for missing camera hardware and insecure context errors', async () => {
		const result = await session.evaluate<{
			missingAlert: string;
			insecureAlert: string;
			closedCleanly: boolean;
		}>(`(async () => {
			Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true });
			Object.defineProperty(window, 'BarcodeDetector', {
				configurable: true,
				writable: true,
				value: class {
					static async getSupportedFormats() { return ['ean_13']; }
					async detect() { return []; }
				},
			});
			Object.defineProperty(navigator, 'mediaDevices', {
				configurable: true,
				value: {
					getUserMedia: async () => {
						const err = new Error('No device');
						err.name = 'NotFoundError';
						throw err;
					},
				},
			});

			window.__remountHarness();
			await new Promise((r) => setTimeout(r, 100));
			const scanButton = Array.from(document.querySelectorAll('button')).find((b) => b.textContent?.includes('Scan ISBN'));
			scanButton?.click();
			await new Promise((r) => setTimeout(r, 120));
			const missingAlert = document.getElementById('isbn-scanner-dialog')?.querySelector('[role="alert"]')?.textContent ?? '';
			Array.from(document.querySelectorAll('#isbn-scanner-dialog button')).find((b) => b.textContent?.includes('Type ISBN manually'))?.click();
			await new Promise((r) => setTimeout(r, 120));

			// Insecure context
			Object.defineProperty(window, 'isSecureContext', { configurable: true, value: false });
			scanButton?.click();
			await new Promise((r) => setTimeout(r, 120));
			const insecureAlert = document.getElementById('isbn-scanner-dialog')?.querySelector('[role="alert"]')?.textContent ?? '';
			Array.from(document.querySelectorAll('#isbn-scanner-dialog button')).find((b) => b.textContent?.includes('Type ISBN manually'))?.click();
			await new Promise((r) => setTimeout(r, 120));

			return {
				missingAlert,
				insecureAlert,
				closedCleanly: !document.getElementById('isbn-scanner-dialog'),
			};
		})()`);

		expect(result.missingAlert).toMatch(/no camera was found/i);
		expect(result.insecureAlert).toMatch(/secure \(https or localhost\)/i);
		expect(result.closedCleanly).toBe(true);
	});

	it('stops active tracks and restores focus on Escape, and stops tracks on tab visibilitychange', async () => {
		const result = await session.evaluate<{
			escapeStopped: number;
			escapeFocusedOpener: boolean;
			hiddenStopped: number;
			hiddenClosed: boolean;
		}>(`(async () => {
			let stoppedTracks = 0;
			const fakeStream = new MediaStream();
			fakeStream.getTracks = () => [{ stop() { stoppedTracks += 1; } }];

			Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true });
			Object.defineProperty(window, 'BarcodeDetector', {
				configurable: true,
				writable: true,
				value: class {
					static async getSupportedFormats() { return ['ean_13']; }
					async detect() { return []; }
				},
			});
			Object.defineProperty(navigator, 'mediaDevices', {
				configurable: true,
				value: { getUserMedia: async () => fakeStream },
			});

			window.__remountHarness();
			await new Promise((r) => setTimeout(r, 100));

			const scanButton = Array.from(document.querySelectorAll('button')).find((b) => b.textContent?.includes('Scan ISBN'));
			scanButton?.focus();
			scanButton?.click();
			await new Promise((r) => setTimeout(r, 120));

			const dialog = document.getElementById('isbn-scanner-dialog');
			dialog?.dispatchEvent(new Event('cancel', { cancelable: true }));
			await new Promise((r) => setTimeout(r, 120));

			const escapeStopped = stoppedTracks;
			const escapeFocusedOpener = document.activeElement === scanButton;

			// Reopen and simulate tab switch (document.hidden = true + visibilitychange)
			scanButton?.click();
			await new Promise((r) => setTimeout(r, 120));

			Object.defineProperty(document, 'hidden', { configurable: true, value: true });
			document.dispatchEvent(new Event('visibilitychange'));
			await new Promise((r) => setTimeout(r, 120));
			Object.defineProperty(document, 'hidden', { configurable: true, value: false });

			return {
				escapeStopped,
				escapeFocusedOpener,
				hiddenStopped: stoppedTracks,
				hiddenClosed: !document.getElementById('isbn-scanner-dialog'),
			};
		})()`);

		expect(result.escapeStopped).toBeGreaterThanOrEqual(1);
		expect(result.escapeFocusedOpener).toBe(true);
		expect(result.hiddenStopped).toBeGreaterThan(result.escapeStopped);
		expect(result.hiddenClosed).toBe(true);
	});

	it('keeps a newer camera session running when an older preview play settles', async () => {
		const result = await session.evaluate<{
			firstPlayStarted: boolean;
			secondPlayStarted: boolean;
			newStreamStillRunning: boolean;
			newSessionKeptScanning: boolean;
			dialogStillOpen: boolean;
		}>(`(async () => {
			let firstPlayResolve;
			let playCount = 0;
			let detectCalls = 0;
			const stoppedTracks = [0, 0];
			const streams = [new MediaStream(), new MediaStream()];
			streams.forEach((stream, index) => {
				stream.getTracks = () => [{ stop() { stoppedTracks[index] += 1; } }];
			});
			let streamIndex = 0;

			Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true });
			Object.defineProperty(HTMLMediaElement.prototype, 'readyState', {
				configurable: true,
				get() { return 4; },
			});
			HTMLMediaElement.prototype.play = function () {
				playCount += 1;
				if (playCount === 1) {
					return new Promise((resolve) => { firstPlayResolve = resolve; });
				}
				return Promise.resolve();
			};
			HTMLMediaElement.prototype.pause = function () {};
			Object.defineProperty(window, 'BarcodeDetector', {
				configurable: true,
				writable: true,
				value: class {
					static async getSupportedFormats() { return ['ean_13']; }
					async detect() {
						detectCalls += 1;
						return [];
					}
				},
			});
			Object.defineProperty(navigator, 'mediaDevices', {
				configurable: true,
				value: { getUserMedia: async () => streams[streamIndex++] },
			});

			window.__remountHarness();
			await new Promise((r) => setTimeout(r, 100));
			const scanButton = Array.from(document.querySelectorAll('button')).find((b) => b.textContent?.includes('Scan ISBN'));
			scanButton?.click();
			await new Promise((r) => setTimeout(r, 100));
			const firstPlayStarted = playCount === 1 && typeof firstPlayResolve === 'function';

			Array.from(document.querySelectorAll('#isbn-scanner-dialog button')).find((b) => b.textContent?.includes('Cancel'))?.click();
			await new Promise((r) => setTimeout(r, 120));
			Array.from(document.querySelectorAll('button')).find((b) => b.textContent?.includes('Scan ISBN'))?.click();
			await new Promise((r) => setTimeout(r, 120));
			const secondPlayStarted = playCount === 2;

			firstPlayResolve?.();
			await new Promise((r) => setTimeout(r, 240));
			const newStreamStillRunning = stoppedTracks[1] === 0;
			const newSessionKeptScanning = detectCalls > 0;
			const dialogStillOpen = Boolean(document.getElementById('isbn-scanner-dialog'));

			Array.from(document.querySelectorAll('#isbn-scanner-dialog button')).find((b) => b.textContent?.includes('Cancel'))?.click();
			await new Promise((r) => setTimeout(r, 80));
			return {
				firstPlayStarted,
				secondPlayStarted,
				newStreamStillRunning,
				newSessionKeptScanning,
				dialogStillOpen,
			};
		})()`);

		expect(result.firstPlayStarted).toBe(true);
		expect(result.secondPlayStarted).toBe(true);
		expect(result.newStreamStillRunning).toBe(true);
		expect(result.newSessionKeptScanning).toBe(true);
		expect(result.dialogStillOpen).toBe(true);
	});

	it('shows recovery options when camera preview playback is rejected', async () => {
		const result = await session.evaluate<{
			alertText: string;
			hasRetry: boolean;
			hasManualEntry: boolean;
			retryStartedCamera: boolean;
		}>(`(async () => {
			let playCount = 0;
			const streams = [new MediaStream(), new MediaStream()];
			let streamIndex = 0;

			Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true });
			Object.defineProperty(HTMLMediaElement.prototype, 'readyState', {
				configurable: true,
				get() { return 4; },
			});
			HTMLMediaElement.prototype.play = function () {
				playCount += 1;
				if (playCount === 1) return Promise.reject(new Error('Playback blocked'));
				return Promise.resolve();
			};
			HTMLMediaElement.prototype.pause = function () {};
			Object.defineProperty(window, 'BarcodeDetector', {
				configurable: true,
				writable: true,
				value: class {
					static async getSupportedFormats() { return ['ean_13']; }
					async detect() { return []; }
				},
			});
			Object.defineProperty(navigator, 'mediaDevices', {
				configurable: true,
				value: { getUserMedia: async () => streams[streamIndex++] },
			});

			window.__remountHarness();
			await new Promise((r) => setTimeout(r, 100));
			Array.from(document.querySelectorAll('button')).find((b) => b.textContent?.includes('Scan ISBN'))?.click();
			await new Promise((r) => setTimeout(r, 120));

			const dialog = document.getElementById('isbn-scanner-dialog');
			const alertText = dialog?.querySelector('[role="alert"]')?.textContent ?? '';
			const buttons = Array.from(dialog?.querySelectorAll('button') ?? []);
			const hasRetry = buttons.some((b) => b.textContent?.includes('Try again'));
			const hasManualEntry = buttons.some((b) => b.textContent?.includes('Type ISBN manually'));
			buttons.find((b) => b.textContent?.includes('Try again'))?.click();
			await new Promise((r) => setTimeout(r, 220));
			const retryStartedCamera =
				playCount === 2 &&
				(document.getElementById('isbn-scanner-dialog')?.querySelector('[role="status"]')?.textContent ?? '').includes('Camera ready');

			Array.from(document.querySelectorAll('#isbn-scanner-dialog button')).find((b) => b.textContent?.includes('Cancel'))?.click();
			await new Promise((r) => setTimeout(r, 80));
			return { alertText, hasRetry, hasManualEntry, retryStartedCamera };
		})()`);

		expect(result.alertText).toMatch(/could not start the camera preview/i);
		expect(result.alertText).toMatch(/type the ISBN manually/i);
		expect(result.hasRetry).toBe(true);
		expect(result.hasManualEntry).toBe(true);
		expect(result.retryStartedCamera).toBe(true);
	});

	it('keeps the batch queue mounted across mode switches and stops its camera when hidden', async () => {
		const result = await session.evaluate<{
			batchPanelHidden: boolean;
			batchPanelVisibleAgain: boolean;
			inputValue: string;
			scannerClosed: boolean;
			cameraRequests: number;
			stoppedTracks: number;
		}>(`(async () => {
			let cameraRequests = 0;
			let stoppedTracks = 0;
			const stream = new MediaStream();
			stream.getTracks = () => [{ stop() { stoppedTracks += 1; } }];
			Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true });
			Object.defineProperty(window, 'BarcodeDetector', {
				configurable: true,
				writable: true,
				value: class {
					static async getSupportedFormats() { return ['ean_13']; }
					async detect() { return []; }
				},
			});
			Object.defineProperty(navigator, 'mediaDevices', {
				configurable: true,
				value: {
					getUserMedia: async () => {
						cameraRequests += 1;
						return stream;
					},
				},
			});
			Object.defineProperty(HTMLMediaElement.prototype, 'readyState', {
				configurable: true,
				get() { return 4; },
			});
			HTMLMediaElement.prototype.play = async function () {};
			HTMLMediaElement.prototype.pause = function () {};

			window.__remountHarness();
			await new Promise((r) => setTimeout(r, 100));
			document.querySelector('[data-check-mode="batch"]')?.click();
			await new Promise((r) => setTimeout(r, 100));
			const batchInput = document.querySelector('[data-batch-isbn-input]');
			if (!(batchInput instanceof HTMLTextAreaElement)) {
				throw new Error('Batch ISBN input was not mounted');
			}
			batchInput.value = '9780441172719';
			batchInput.dispatchEvent(new Event('input', { bubbles: true }));
			document.querySelector('[data-batch-scan-stack]')?.click();
			await new Promise((r) => setTimeout(r, 180));
			document.querySelector('[data-check-mode="single"]')?.click();
			await new Promise((r) => setTimeout(r, 260));
			const batchPanel = document.querySelector('[data-check-batch-panel]');
			const batchPanelHidden = batchPanel instanceof HTMLElement && batchPanel.hidden;
			const scannerClosed = !document.getElementById('isbn-scanner-dialog');
			document.querySelector('[data-check-mode="batch"]')?.click();
			await new Promise((r) => setTimeout(r, 100));
			const visiblePanel = document.querySelector('[data-check-batch-panel]');
			return {
				batchPanelHidden,
				batchPanelVisibleAgain: visiblePanel instanceof HTMLElement && !visiblePanel.hidden,
				inputValue: document.querySelector('[data-batch-isbn-input]')?.value ?? '',
				scannerClosed,
				cameraRequests,
				stoppedTracks,
			};
		})()`);

		expect(result.batchPanelHidden).toBe(true);
		expect(result.batchPanelVisibleAgain).toBe(true);
		expect(result.inputValue).toBe('9780441172719');
		expect(result.scannerClosed).toBe(true);
		expect(result.cameraRequests).toBe(1);
		expect(result.stoppedTracks).toBeGreaterThanOrEqual(1);
	});
});
