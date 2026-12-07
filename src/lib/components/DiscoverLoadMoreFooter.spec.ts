import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import DiscoverLoadMoreFooter from './DiscoverLoadMoreFooter.svelte';
import { discoverSentinel } from '#lib/actions/discover-sentinel.js';
import { CdpBrowserSession, compileSvelteClientBundle } from './svelte-dom-test-harness';

const DISABLED_BUTTON_ATTR = /<button\b[^>]*\sdisabled(?:=""|(?=[\s>]))/;

afterEach(() => {
	vi.unstubAllGlobals();
});

describe('DiscoverLoadMoreFooter and discoverSentinel', () => {
	it('renders Load more normally and an inline alert + Try again button when pagination fails', () => {
		const normal = render(DiscoverLoadMoreFooter, {
			props: {
				observeEnabled: true,
				loading: false,
				error: '',
				onLoadMore: () => {}
			}
		});
		expect(normal.body).not.toContain('role="alert"');
		expect(normal.body).toContain('Load more');
		expect(normal.body).toContain('aria-disabled="false"');
		expect(normal.body).toContain('aria-busy="false"');
		expect(normal.body).not.toMatch(DISABLED_BUTTON_ATTR);

		const loadingRender = render(DiscoverLoadMoreFooter, {
			props: {
				observeEnabled: true,
				loading: true,
				error: '',
				onLoadMore: () => {}
			}
		});
		expect(loadingRender.body).toContain('aria-disabled="true"');
		expect(loadingRender.body).toContain('aria-busy="true"');
		expect(loadingRender.body).not.toMatch(DISABLED_BUTTON_ATTR);

		const failed = render(DiscoverLoadMoreFooter, {
			props: {
				observeEnabled: true,
				loading: false,
				error: "Bookward's recommendation engine is unavailable.",
				onLoadMore: () => {}
			}
		});
		expect(failed.body).toContain('role="alert"');
		expect(failed.body).toContain("Bookward's recommendation engine is unavailable.");
		expect(failed.body).toContain('Try again');
	});

	it('pauses IntersectionObserver pagination while error is non-empty and resumes once cleared', () => {
		const observers: Array<{
			callback: IntersectionObserverCallback;
			observe: ReturnType<typeof vi.fn>;
			disconnect: ReturnType<typeof vi.fn>;
		}> = [];

		vi.stubGlobal(
			'IntersectionObserver',
			class {
				observe = vi.fn();
				disconnect = vi.fn();
				constructor(callback: IntersectionObserverCallback) {
					observers.push({ callback, observe: this.observe, disconnect: this.disconnect });
				}
			}
		);

		const onIntersect = vi.fn();
		const node = {} as HTMLElement;
		const action = discoverSentinel(node, {
			enabled: true,
			loading: false,
			error: '',
			onIntersect
		});

		expect(observers).toHaveLength(1);
		expect(observers[0]?.observe).toHaveBeenCalledWith(node);

		observers[0]?.callback(
			[{ isIntersecting: true } as IntersectionObserverEntry],
			{} as IntersectionObserver
		);
		expect(onIntersect).toHaveBeenCalledTimes(1);

		// When a pagination request fails, error becomes non-empty and observer disconnects.
		action.update({
			enabled: true,
			loading: false,
			error: 'Recommendations could not be loaded.',
			onIntersect
		});
		expect(observers[0]?.disconnect).toHaveBeenCalledTimes(1);

		// Any stale callback while in the error state is ignored.
		observers[0]?.callback(
			[{ isIntersecting: true } as IntersectionObserverEntry],
			{} as IntersectionObserver
		);
		expect(onIntersect).toHaveBeenCalledTimes(1);

		// After retry succeeds (error cleared, loading false), observer reconnects.
		action.update({
			enabled: true,
			loading: false,
			error: '',
			onIntersect
		});
		expect(observers).toHaveLength(2);
		observers[1]?.callback(
			[{ isIntersecting: true } as IntersectionObserverEntry],
			{} as IntersectionObserver
		);
		expect(onIntersect).toHaveBeenCalledTimes(2);

		action.destroy();
		expect(observers[1]?.disconnect).toHaveBeenCalledTimes(1);
	});

	it('re-observes when resetKey advances normally, while staying disconnected if error is set', () => {
		const observers: Array<{
			observe: ReturnType<typeof vi.fn>;
			disconnect: ReturnType<typeof vi.fn>;
		}> = [];

		vi.stubGlobal(
			'IntersectionObserver',
			class {
				observe = vi.fn();
				disconnect = vi.fn();
				constructor() {
					observers.push({ observe: this.observe, disconnect: this.disconnect });
				}
			}
		);

		const onIntersect = vi.fn();
		const node = {} as HTMLElement;
		const action = discoverSentinel(node, {
			enabled: true,
			loading: false,
			error: '',
			resetKey: '8:24',
			onIntersect
		});
		expect(observers).toHaveLength(1);

		action.update({
			enabled: true,
			loading: false,
			error: '',
			resetKey: '16:24',
			onIntersect
		});
		expect(observers[0]?.disconnect).toHaveBeenCalledTimes(1);
		expect(observers).toHaveLength(2);

		action.update({
			enabled: true,
			loading: false,
			error: 'Recommendations could not be loaded.',
			resetKey: '16:32',
			onIntersect
		});
		expect(observers[1]?.disconnect).toHaveBeenCalledTimes(1);
		expect(observers).toHaveLength(2);

		action.destroy();
	});

	it('passes scrollable <main> as IntersectionObserver root on mobile and reconnects when switching to window scroll', () => {
		const observers: Array<{
			options?: IntersectionObserverInit;
			observe: ReturnType<typeof vi.fn>;
			disconnect: ReturnType<typeof vi.fn>;
		}> = [];
		const resizeListeners = new Set<() => void>();

		vi.stubGlobal(
			'IntersectionObserver',
			class {
				observe = vi.fn();
				disconnect = vi.fn();
				constructor(_cb: IntersectionObserverCallback, options?: IntersectionObserverInit) {
					observers.push({ options, observe: this.observe, disconnect: this.disconnect });
				}
			}
		);

		let mainOverflowY = 'auto';
		const mainEl = { style: {} } as unknown as HTMLElement;
		vi.stubGlobal('getComputedStyle', (el: unknown) => ({
			overflowY: el === mainEl ? mainOverflowY : 'visible'
		}));
		vi.stubGlobal('window', {
			addEventListener: (type: string, fn: () => void) => {
				if (type === 'resize') resizeListeners.add(fn);
			},
			removeEventListener: (type: string, fn: () => void) => {
				if (type === 'resize') resizeListeners.delete(fn);
			}
		});

		const node = {
			closest: (selector: string) => (selector === 'main' ? mainEl : null)
		} as unknown as HTMLElement;

		const onIntersect = vi.fn();
		const action = discoverSentinel(node, {
			enabled: true,
			loading: false,
			error: '',
			onIntersect
		});

		expect(observers).toHaveLength(1);
		expect(observers[0]?.options).toEqual({
			root: mainEl,
			rootMargin: '240px 0px'
		});

		// Crossing >= 48rem or <= 20rem height switches <main> to overflow-y: visible (viewport root)
		mainOverflowY = 'visible';
		for (const listener of resizeListeners) listener();

		expect(observers[0]?.disconnect).toHaveBeenCalledTimes(1);
		expect(observers).toHaveLength(2);
		expect(observers[1]?.options).toEqual({
			rootMargin: '240px 0px'
		});

		action.destroy();
		expect(resizeListeners.size).toBe(0);
	});
});

describe('DiscoverLoadMoreFooter real Svelte 5 client DOM interactions', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/__virtual_footer_entry.ts',
			files: {
				'src/lib/components/__virtual_FooterHost.svelte': `
					<script lang="ts">
						import DiscoverLoadMoreFooter from './DiscoverLoadMoreFooter.svelte';

						let loading = $state(false);
						let error = $state('');
						let loadCount = $state(0);

						function handleLoadMore() {
							loadCount += 1;
							error = '';
							loading = true;
						}

						(window as unknown as {
							__settleSuccess: () => void;
							__settleError: (msg: string) => void;
						}).__settleSuccess = () => {
							loading = false;
							error = '';
						};
						(window as unknown as {
							__settleSuccess: () => void;
							__settleError: (msg: string) => void;
						}).__settleError = (msg: string) => {
							loading = false;
							error = msg;
						};
					</script>

					<div id="scroll-spacer" style="display: none; height: 1400px;"></div>
					<DiscoverLoadMoreFooter
						observeEnabled={false}
						{loading}
						{error}
						onLoadMore={handleLoadMore}
					/>
					<output id="footer-state">{loadCount}:{String(loading)}:{error}</output>
					<nav id="demoted-mobile-nav" aria-label="Mobile navigation" style="display: none;">
						<button id="following-nav-btn" type="button" style="height: 128px;">Sources</button>
					</nav>
					<dialog id="following-dialog">
						<button id="dialog-close-btn" type="button">Close</button>
					</dialog>
				`,
				'src/lib/components/__virtual_footer_entry.ts': `
					import { flushSync, mount } from 'svelte';
					import FooterHost from './__virtual_FooterHost.svelte';

					mount(FooterHost, { target: document.getElementById('app')! });
					(window as unknown as { __flush: typeof flushSync }).__flush = flushSync;
				`
			}
		});
		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
	}, 30_000);

	afterAll(async () => {
		await session?.close();
	});

	it('retains focus on Load more across loading, blocks duplicate clicks, and retains focus across Try again and recovery', async () => {
		const result = await session.evaluate<{
			focusedWhileLoading: boolean;
			disabledWhileLoading: boolean;
			ariaDisabledWhileLoading: string | null;
			ariaBusyWhileLoading: string | null;
			stateAfterDuplicateClick: string;
			focusedOnTryAgain: boolean;
			labelOnError: string;
			focusedAfterRecovery: boolean;
			labelAfterRecovery: string;
		}>(`
			(() => {
				const btn = document.querySelector('button');
				btn.focus();
				btn.click();
				window.__flush();

				const focusedWhileLoading = document.activeElement === btn;
				const disabledWhileLoading = btn.disabled;
				const ariaDisabledWhileLoading = btn.getAttribute('aria-disabled');
				const ariaBusyWhileLoading = btn.getAttribute('aria-busy');

				// Duplicate click while loading must be ignored
				btn.click();
				window.__flush();
				const stateAfterDuplicateClick = document.getElementById('footer-state').textContent ?? '';

				// Settle into error state and verify focus stays on Try again
				window.__settleError('Engine unavailable.');
				window.__flush();
				const focusedOnTryAgain = document.activeElement === btn;
				const labelOnError = (btn.textContent ?? '').trim();

				// Retry from Try again and settle back to Load more
				btn.click();
				window.__flush();
				window.__settleSuccess();
				window.__flush();
				const focusedAfterRecovery = document.activeElement === btn;
				const labelAfterRecovery = (btn.textContent ?? '').trim();

				return {
					focusedWhileLoading,
					disabledWhileLoading,
					ariaDisabledWhileLoading,
					ariaBusyWhileLoading,
					stateAfterDuplicateClick,
					focusedOnTryAgain,
					labelOnError,
					focusedAfterRecovery,
					labelAfterRecovery
				};
			})()
		`);

		expect(result).toEqual({
			focusedWhileLoading: true,
			disabledWhileLoading: false,
			ariaDisabledWhileLoading: 'true',
			ariaBusyWhileLoading: 'true',
			stateAfterDuplicateClick: '1:true:',
			focusedOnTryAgain: true,
			labelOnError: 'Try again',
			focusedAfterRecovery: true,
			labelAfterRecovery: 'Load more'
		});
	});

	it('preserves keyboard focus and :focus-visible across Enter/Space activation, ignores repeated presses while pending, and recovers after failure', async () => {
		await session.evaluate(`
			(() => {
				window.__settleSuccess();
				window.__flush();
				document.querySelector('button').focus();
			})()
		`);

		// Activate via real CDP Enter key and verify keyboard :focus-visible modality
		await session.pressKey('Enter');
		// Repeated Enter and Space while loading must be suppressed without losing focus
		await session.pressKey('Enter');
		await session.pressKey(' ');

		const whilePending = await session.evaluate<{
			focused: boolean;
			focusVisible: boolean;
			ariaDisabled: string | null;
			state: string;
		}>(`
			(() => {
				window.__flush();
				const btn = document.querySelector('button');
				return {
					focused: document.activeElement === btn,
					focusVisible: btn.matches(':focus-visible'),
					ariaDisabled: btn.getAttribute('aria-disabled'),
					state: document.getElementById('footer-state').textContent ?? ''
				};
			})()
		`);

		expect(whilePending).toEqual({
			focused: true,
			focusVisible: true,
			ariaDisabled: 'true',
			state: '3:true:'
		});

		// Fail request -> button transitions to Try again and keeps keyboard focus
		await session.evaluate(`
			(() => {
				window.__settleError('Temporary timeout.');
				window.__flush();
			})()
		`);

		// Press Space to retry after failure, then settle success
		await session.pressKey(' ');
		const afterRetry = await session.evaluate<{
			stateDuringRetry: string;
			focusedAfterSuccess: boolean;
			focusVisibleAfterSuccess: boolean;
			ariaDisabledAfterSuccess: string | null;
			labelAfterSuccess: string;
		}>(`
			(() => {
				window.__flush();
				const stateDuringRetry = document.getElementById('footer-state').textContent ?? '';
				window.__settleSuccess();
				window.__flush();
				const btn = document.querySelector('button');
				return {
					stateDuringRetry,
					focusedAfterSuccess: document.activeElement === btn,
					focusVisibleAfterSuccess: btn.matches(':focus-visible'),
					ariaDisabledAfterSuccess: btn.getAttribute('aria-disabled'),
					labelAfterSuccess: (btn.textContent ?? '').trim()
				};
			})()
		`);

		expect(afterRetry).toEqual({
			stateDuringRetry: '4:true:',
			focusedAfterSuccess: true,
			focusVisibleAfterSuccess: true,
			ariaDisabledAfterSuccess: 'false',
			labelAfterSuccess: 'Load more'
		});
	});

	it('scrolls a focused control following the footer back into view when an inline error alert pushes it below the viewport', async () => {
		const displacement = await session.evaluate<{
			innerHeight: number;
			beforeScrollY: number;
			beforeBottom: number;
			alertHeight: number;
			afterScrollY: number;
			afterTop: number;
			afterBottom: number;
			stillFocused: boolean;
			dialogScrollUnchanged: boolean;
			dialogStillFocused: boolean;
		}>(`
			(() => {
				const spacer = document.getElementById('scroll-spacer');
				const nav = document.getElementById('demoted-mobile-nav');
				const navBtn = document.getElementById('following-nav-btn');
				const dialog = document.getElementById('following-dialog');
				const dialogBtn = document.getElementById('dialog-close-btn');
				try {
					window.__settleSuccess();
					window.__flush();

					spacer.style.display = 'block';
					spacer.style.height = String(window.innerHeight + 600) + 'px';
					nav.style.display = 'block';

					navBtn.focus();
					navBtn.scrollIntoView({ block: 'end', behavior: 'instant' });
					const beforeScrollY = window.scrollY;
					const beforeBottom = navBtn.getBoundingClientRect().bottom;

					window.__settleError(
						'Recommendations could not be loaded (404). Bookward could not reach the pagination endpoint.'
					);
					window.__flush();

					const alertEl = document.querySelector('[data-pagination-footer] [role="alert"]');
					const alertHeight = alertEl ? alertEl.getBoundingClientRect().height : 0;
					const afterRect = navBtn.getBoundingClientRect();
					const afterScrollY = window.scrollY;
					const stillFocused = document.activeElement === navBtn;

					// Reset and verify focus inside an open modal <dialog> is not scrolled
					window.__settleSuccess();
					window.__flush();
					window.scrollTo(0, beforeScrollY);
					dialog.showModal();
					dialogBtn.focus();
					const dialogScrollBefore = window.scrollY;
					window.__settleError('Engine unavailable.');
					window.__flush();
					const dialogScrollUnchanged = window.scrollY === dialogScrollBefore;
					const dialogStillFocused = document.activeElement === dialogBtn;
					dialog.close();

					return {
						innerHeight: window.innerHeight,
						beforeScrollY,
						beforeBottom,
						alertHeight,
						afterScrollY,
						afterTop: afterRect.top,
						afterBottom: afterRect.bottom,
						stillFocused,
						dialogScrollUnchanged,
						dialogStillFocused
					};
				} finally {
					if (dialog.open) dialog.close();
					spacer.style.display = 'none';
					nav.style.display = 'none';
					window.scrollTo(0, 0);
				}
			})()
		`);

		expect(displacement.alertHeight).toBeGreaterThan(0);
		expect(displacement.stillFocused).toBe(true);
		expect(displacement.beforeBottom).toBeLessThanOrEqual(displacement.innerHeight + 1);
		expect(displacement.afterScrollY).toBeGreaterThan(displacement.beforeScrollY);
		expect(displacement.afterTop).toBeGreaterThanOrEqual(0);
		expect(displacement.afterBottom).toBeLessThanOrEqual(displacement.innerHeight + 1);
		expect(displacement.dialogScrollUnchanged).toBe(true);
		expect(displacement.dialogStillFocused).toBe(true);
	});
});
