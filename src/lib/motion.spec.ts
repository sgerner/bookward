import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { compile } from '@tailwindcss/node';
import { compile as compileSvelte } from 'svelte/compiler';
import { render } from 'svelte/server';
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest';
import {
	REDUCED_MOTION_QUERY,
	motionDelay,
	motionDuration,
	motionScrollBehavior,
	prefersReducedMotion,
} from './motion';
import { CdpBrowserSession } from './components/svelte-dom-test-harness';

const { mockPage } = vi.hoisted(() => ({
	mockPage: {
		url: new URL('http://bookward.test/?view=settings'),
		shallow: null as { url: URL } | null,
	},
}));

vi.mock('$app/state', () => ({
	page: mockPage,
}));

vi.mock('$app/navigation', () => ({
	invalidateAll: vi.fn(),
	pushState: vi.fn(),
}));

vi.mock('$app/forms', () => ({
	enhance: vi.fn(),
	applyAction: vi.fn(),
	deserialize: vi.fn(),
}));

import Page from '../routes/+page.svelte';
import { load } from '../routes/+page.js';
import LoginPage from '../routes/login/+page.svelte';

function createSettingsPageData(deliveryStatus: 'pending' | 'sent' | 'failed') {
	return {
		user: {
			user_id: 'user-1',
			profile_id: 'profile-1',
			username: 'reader',
			display_name: 'Reader',
			role: 'admin',
		},
		recommendation_run_id: 'run-1',
		books: [
			{
				id: 101,
				title: 'The Left Hand of Darkness',
				author: 'Ursula K. Le Guin',
				status: 'recommended',
				score: 94.2,
				genres: ['Speculative Fiction'],
				cover_url: 'https://covers.example/lhod.jpg',
				published_on: '1969-03-01',
				published_kind: 'day',
				content_warnings: 'Grief',
				synopsis: 'An envoy visits the winter world of Gethen.',
				explanation: ['Matches high-rated speculative classics.'],
				reason: '',
				source_url: 'https://books.example/lhod',
				metadata_confidence: 0.95,
				recommendation_run_id: 'run-1',
			},
		],
		recommendations_has_more: false,
		recommendation_genres: ['Speculative Fiction'],
		decisions: [],
		decisions_has_more: false,
		decision_genres: [],
		history: [],
		readCount: 4,
		backupStatus: {
			enabled: false,
			interval_hours: 24,
			retention_count: 14,
			last_success_at: null,
			last_error: null,
			next_backup_at: null,
			backups: [],
		},
		digestReview: { requested: false, ids: [], books: [] },
		sources: [],
		profile: {
			goodreads_url: '',
			goodreads_rss_last_sync_at: '',
			goodreads_rss_last_status: '',
			goodreads_rss_last_attempt_at: '',
			goodreads_rss_last_error: '',
			default_source_enabled: 1,
			librar_url: '',
			librar_connected: 0,
			embedding_backend: 'local',
			embedding_model: 'local-hash-v1',
			embedding_url: '',
			embedding_api_key_set: false,
			nyt_api_key_set: false,
			librarr_url: '',
			librarr_api_key_set: false,
			librarr_media_type: 'audiobook',
			source_sync_interval_hours: 24,
			digest: {
				enabled: true,
				channels: ['email'] as Array<'discord' | 'email'>,
				day: 5,
				time: '14:00',
				timezone: 'UTC',
				minimum_score: 60,
				maximum_books: 5,
				only_new: true,
				app_url: 'https://bookward.example',
				discord_webhook_set: false,
				email_to: 'reader@example.org',
				email_from: 'digest@example.org',
				smtp_host: 'smtp.example.org',
				smtp_port: 587,
				smtp_security: 'starttls',
				smtp_username_set: false,
				smtp_password_set: false,
				last_period: '2026-W48',
				last_delivery: {
					id: 17,
					channel: 'email' as const,
					status: deliveryStatus,
					sent_at: deliveryStatus === 'sent' ? '2026-11-28T14:00:00Z' : null,
					updated_at: '2026-11-28T14:00:00Z',
					error: deliveryStatus === 'failed' ? 'Connection refused' : null,
				},
			},
			associations: {
				openlibrary_enabled: false,
				openlibrary_contact: '',
				librarything_enabled: false,
				librarything_api_key_set: false,
				google_books_api_key_set: false,
			},
			llm_rerank: {
				enabled: false,
				provider: '',
				api_url: '',
				api_key_set: false,
				model: '',
			},
			api_tokens: [],
		},
	};
}

describe('shared reduced-motion module (src/lib/motion.ts)', () => {
	afterEach(() => {
		vi.unstubAllGlobals();
	});

	it('resolves prefersReducedMotion, motionDuration, motionDelay, and motionScrollBehavior safely across SSR and browsers', () => {
		vi.unstubAllGlobals();
		expect(prefersReducedMotion()).toBe(false);
		expect(motionDuration(240)).toBe(240);
		expect(motionDelay(3)).toBe(108);
		expect(motionDelay(10)).toBe(180);
		expect(motionScrollBehavior()).toBe('smooth');

		const defaultWin = {
			matchMedia: vi.fn((query: string) => ({
				matches: false,
				media: query,
			})) as unknown as Window['matchMedia'],
		};
		expect(prefersReducedMotion(defaultWin)).toBe(false);
		expect(defaultWin.matchMedia).toHaveBeenCalledWith(REDUCED_MOTION_QUERY);
		expect(motionDuration(300, defaultWin)).toBe(300);
		expect(motionDelay(2, 20, 180, defaultWin)).toBe(40);
		expect(motionScrollBehavior(defaultWin)).toBe('smooth');

		const reducedWin = {
			matchMedia: vi.fn(() => ({ matches: true })) as unknown as Window['matchMedia'],
		};
		expect(prefersReducedMotion(reducedWin)).toBe(true);
		expect(motionDuration(300, reducedWin)).toBe(0);
		expect(motionDelay(4, 36, 180, reducedWin)).toBe(0);
		expect(motionScrollBehavior(reducedWin)).toBe('auto');

		vi.stubGlobal('window', reducedWin);
		expect(prefersReducedMotion()).toBe(true);
		expect(motionDuration(180)).toBe(0);
		expect(motionScrollBehavior()).toBe('auto');

		const throwingWin = {
			matchMedia: vi.fn(() => {
				throw new Error('matchMedia blocked');
			}) as unknown as Window['matchMedia'],
		};
		expect(prefersReducedMotion(throwingWin)).toBe(false);
		expect(motionDuration(150, throwingWin)).toBe(150);
		expect(motionScrollBehavior(throwingWin)).toBe('smooth');
		expect(prefersReducedMotion(null)).toBe(false);
	});

	it('consolidates reduced-motion helpers across routes and components and removes local login-submit override', () => {
		const sharedConsumers = [
			'src/routes/+page.svelte',
			'src/routes/+error.svelte',
			'src/lib/components/ThemePicker.svelte',
			'src/lib/components/BookCoverTrigger.svelte',
			'src/lib/components/MarkReadErrorAlert.svelte',
		];

		for (const relPath of sharedConsumers) {
			const source = readFileSync(join(process.cwd(), relPath), 'utf8');
			expect(source, `${relPath} should import #lib/motion.js`).toContain('#lib/motion.js');
			expect(source, `${relPath} should not redefine motionDuration`).not.toMatch(
				/function\s+motionDuration\b/,
			);
			expect(source, `${relPath} should not inline prefers-reduced-motion matchMedia`).not.toContain(
				'prefers-reduced-motion',
			);
		}

		const loginSource = readFileSync(
			join(process.cwd(), 'src/routes/login/+page.svelte'),
			'utf8',
		);
		expect(loginSource).not.toContain('prefers-reduced-motion');
	});
});

describe('Settings Weekly Digest delivery status icon', () => {
	it('renders a static Clock icon without animate-spin when last_delivery.status is pending', async () => {
		mockPage.url = new URL('http://bookward.test/?view=settings');
		mockPage.shallow = null;

		const pendingData = await load({
			url: mockPage.url,
			data: createSettingsPageData('pending') as never,
		} as never);
		const pendingRender = render(Page, {
			props: {
				data: pendingData as never,
				form: null,
			},
		});

		const bannerIdx = pendingRender.body.indexOf('Email weekly delivery');
		expect(bannerIdx).toBeGreaterThan(-1);
		const bannerSnippet = pendingRender.body.slice(
			Math.max(0, bannerIdx - 450),
			bannerIdx + 350,
		);
		expect(bannerSnippet).toContain('pending');
		expect(bannerSnippet).toContain('lucide-clock');
		expect(bannerSnippet).not.toContain('animate-spin');

		const failedData = await load({
			url: mockPage.url,
			data: createSettingsPageData('failed') as never,
		} as never);
		const failedRender = render(Page, {
			props: {
				data: failedData as never,
				form: null,
			},
		});
		const failedIdx = failedRender.body.indexOf('Email weekly delivery');
		expect(failedIdx).toBeGreaterThan(-1);
		const failedSnippet = failedRender.body.slice(Math.max(0, failedIdx - 450), failedIdx + 450);
		expect(failedSnippet).toContain('lucide-triangle-alert');
		expect(failedSnippet).not.toContain('animate-spin');
	});
});

describe('global CSS motion caps and prefers-reduced-motion compilation (WCAG 2.2 SC 2.2.2 & C39)', () => {
	let compiledLayoutCss = '';
	let loginScopedCss = '';
	let switchScopedCss = '';
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const stylesheetPath = join(process.cwd(), 'src/routes/layout.css');
		const stylesheet = readFileSync(stylesheetPath, 'utf8');
		const compiler = await compile(stylesheet, {
			base: dirname(stylesheetPath),
			from: stylesheetPath,
			onDependency: () => undefined,
		});
		compiledLayoutCss = compiler.build([
			'animate-spin',
			'transition',
			'sm:transition',
			'transition-transform',
			'transition-all',
			'duration-300',
			'sm:duration-500',
			'hover:-translate-y-1',
			'sm:group-hover:scale-[1.05]',
			'group-hover:translate-x-0.5',
			'group-open/details:rotate-180',
			'opacity-75',
			'sm:opacity-100',
			'disabled:opacity-50',
			'btn',
			'card',
			'group',
			'group/details',
			'preset-tonal-surface',
			'preset-filled-primary-500',
		]);

		const loginSvelte = readFileSync(
			join(process.cwd(), 'src/routes/login/+page.svelte'),
			'utf8',
		);
		loginScopedCss =
			compileSvelte(loginSvelte, { filename: 'src/routes/login/+page.svelte' }).css?.code ?? '';

		const switchSvelte = readFileSync(
			join(process.cwd(), 'src/lib/components/SwitchControl.svelte'),
			'utf8',
		);
		switchScopedCss =
			compileSvelte(switchSvelte, {
				filename: 'src/lib/components/SwitchControl.svelte',
			}).css?.code ?? '';

		session = await CdpBrowserSession.launch(
			{ width: 1280, height: 800 },
			{ forceReducedMotion: false },
		);
	}, 30_000);

	afterAll(async () => {
		await session?.close();
	});

	it('emits 5-iteration spin cap and @media (prefers-reduced-motion: reduce) rules in compiled layout.css', () => {
		expect(compiledLayoutCss).toContain('--animate-spin: spin 1s linear 5');
		expect(compiledLayoutCss).toMatch(
			/\.animate-spin\s*\{\s*animation-iteration-count:\s*5;\s*\}/,
		);
		expect(compiledLayoutCss).toMatch(
			/@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[\s\S]*?\.animate-spin\s*\{\s*animation:\s*none\s*!important;\s*\}[\s\S]*?transition-duration:\s*0s\s*!important;/,
		);
	});

	it('computes 5 spin iterations under default motion and animation-name: none + 0s transitions under reduced motion across / and /login while preserving focus, color, opacity, and aria-busy cues', async () => {
		mockPage.url = new URL('http://bookward.test/');
		mockPage.shallow = null;
		const homeSsr = render(Page, {
			props: {
				data: createSettingsPageData('sent') as never,
				form: null,
			},
		});
		const loginSsr = render(LoginPage, {
			props: {
				data: { setup_required: false, oidc_enabled: false, next: '/', error: '' } as never,
				form: null,
			},
		});

		const loginHashMatch = loginScopedCss.match(/\.login-submit\.(svelte-[a-z0-9]+)/);
		const loginScopeClass = loginHashMatch ? loginHashMatch[1] : '';
		const switchHashMatch = switchScopedCss.match(/\.switch-thumb\.(svelte-[a-z0-9]+)/);
		const switchScopeClass = switchHashMatch ? switchHashMatch[1] : '';

		await session.loadBundle({
			css: `${compiledLayoutCss}\n${loginScopedCss}\n${switchScopedCss}`,
			js: `
				document.getElementById('app').innerHTML = ${JSON.stringify(`
					<div id="home-probe">${homeSsr.body}</div>
					<div id="login-probe">${loginSsr.body}</div>
				`)} + \`
					<div id="spinner-probes">
						<svg id="home-sync-spinner" class="animate-spin"></svg>
						<button id="login-submitting-btn" class="login-submit btn group ${loginScopeClass}" aria-busy="true" disabled>
							<svg id="login-spinner" class="shrink-0 animate-spin ${loginScopeClass}"></svg>
						</button>
						<button id="login-idle-btn" class="login-submit btn group ${loginScopeClass}" aria-busy="false">
							<svg id="login-arrow" class="shrink-0 transition-transform group-hover:translate-x-0.5 ${loginScopeClass}"></svg>
						</button>
						<button id="switch-probe" role="switch" aria-checked="true" aria-busy="true" data-checked="true" data-tone="secondary" class="switch-control transition disabled:opacity-50 ${switchScopeClass}" disabled>
							<span id="switch-thumb-probe" data-checked="true" class="switch-thumb ${switchScopeClass}"></span>
						</button>
						<input id="input-focus-probe" class="input" value="test" />
					</div>
				\`;
			`,
		});

		// 1. Default motion (prefers-reduced-motion: no-preference)
		await session.send('Emulation.setEmulatedMedia', {
			features: [{ name: 'prefers-reduced-motion', value: 'no-preference' }],
		});

		const defaultComputed = await session.evaluate<{
			matchesReduced: boolean;
			homeSpinName: string;
			homeSpinDuration: string;
			homeSpinIterations: string;
			loginSpinIterations: string;
			cardTransitionDuration: string;
			arrowTransitionDuration: string;
		}>(`
			(() => {
				const homeSpin = getComputedStyle(document.getElementById('home-sync-spinner'));
				const loginSpin = getComputedStyle(document.getElementById('login-spinner'));
				const card = document.querySelector('#home-probe article.card');
				const arrow = getComputedStyle(document.getElementById('login-arrow'));
				return {
					matchesReduced: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
					homeSpinName: homeSpin.animationName,
					homeSpinDuration: homeSpin.animationDuration,
					homeSpinIterations: homeSpin.animationIterationCount,
					loginSpinIterations: loginSpin.animationIterationCount,
					cardTransitionDuration: card ? getComputedStyle(card).transitionDuration : '',
					arrowTransitionDuration: arrow.transitionDuration,
				};
			})()
		`);

		expect(defaultComputed.matchesReduced).toBe(false);
		expect(defaultComputed.homeSpinName).toBe('spin');
		expect(defaultComputed.homeSpinDuration).toBe('1s');
		expect(defaultComputed.homeSpinIterations).toBe('5');
		expect(defaultComputed.loginSpinIterations).toBe('5');
		expect(defaultComputed.cardTransitionDuration).toBe('0.3s');
		expect(defaultComputed.arrowTransitionDuration).toBe('0.15s');

		// 2. Reduced motion (prefers-reduced-motion: reduce)
		await session.send('Emulation.setEmulatedMedia', {
			features: [{ name: 'prefers-reduced-motion', value: 'reduce' }],
		});

		const reducedComputed = await session.evaluate<{
			matchesReduced: boolean;
			homeSpinName: string;
			loginSpinName: string;
			cardTransitionDuration: string;
			coverTransitionDuration: string;
			chevronTransitionDuration: string;
			loginSubmitTransitionDuration: string;
			arrowTransitionDuration: string;
			switchTransitionDuration: string;
			switchThumbTransitionDuration: string;
			switchDisabledOpacity: string;
			switchBusy: string | null;
			switchThumbTransform: string;
			loginBusy: string | null;
			inputFocusOutlineStyle: string;
		}>(`
			(() => {
				const homeSpin = getComputedStyle(document.getElementById('home-sync-spinner'));
				const loginSpin = getComputedStyle(document.getElementById('login-spinner'));
				const card = document.querySelector('#home-probe article.card');
				const cover = document.querySelector('#home-probe article.card img');
				const chevron = document.querySelector('#home-probe details summary svg:last-of-type');
				const loginSubmit = document.getElementById('login-idle-btn');
				const loginSubmitting = document.getElementById('login-submitting-btn');
				const arrow = document.getElementById('login-arrow');
				const sw = document.getElementById('switch-probe');
				const swThumb = document.getElementById('switch-thumb-probe');
				const input = document.getElementById('input-focus-probe');
				input.focus();
				return {
					matchesReduced: window.matchMedia('(prefers-reduced-motion: reduce)').matches,
					homeSpinName: homeSpin.animationName,
					loginSpinName: loginSpin.animationName,
					cardTransitionDuration: card ? getComputedStyle(card).transitionDuration : '',
					coverTransitionDuration: cover ? getComputedStyle(cover).transitionDuration : '',
					chevronTransitionDuration: chevron ? getComputedStyle(chevron).transitionDuration : '',
					loginSubmitTransitionDuration: getComputedStyle(loginSubmit).transitionDuration,
					arrowTransitionDuration: getComputedStyle(arrow).transitionDuration,
					switchTransitionDuration: getComputedStyle(sw).transitionDuration,
					switchThumbTransitionDuration: getComputedStyle(swThumb).transitionDuration,
					switchDisabledOpacity: getComputedStyle(sw).opacity,
					switchBusy: sw.getAttribute('aria-busy'),
					switchThumbTransform: getComputedStyle(swThumb).transform,
					loginBusy: loginSubmitting.getAttribute('aria-busy'),
					inputFocusOutlineStyle: getComputedStyle(input).outlineStyle,
				};
			})()
		`);

		expect(reducedComputed.matchesReduced).toBe(true);
		expect(reducedComputed.homeSpinName).toBe('none');
		expect(reducedComputed.loginSpinName).toBe('none');
		expect(reducedComputed.cardTransitionDuration).toBe('0s');
		expect(reducedComputed.coverTransitionDuration).toBe('0s');
		expect(reducedComputed.chevronTransitionDuration).toBe('0s');
		expect(reducedComputed.loginSubmitTransitionDuration).toBe('0s');
		expect(reducedComputed.arrowTransitionDuration).toBe('0s');
		expect(reducedComputed.switchTransitionDuration).toBe('0s');
		expect(reducedComputed.switchThumbTransitionDuration).toBe('0s');
		// Preserves opacity cues, aria-busy, checked thumb position, and focus rings
		expect(reducedComputed.switchDisabledOpacity).toBe('0.5');
		expect(reducedComputed.switchBusy).toBe('true');
		expect(reducedComputed.switchThumbTransform).not.toBe('none');
		expect(reducedComputed.loginBusy).toBe('true');
		expect(reducedComputed.inputFocusOutlineStyle).toBe('solid');
	});
});
