import { existsSync, readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig, type Plugin, type TestProjectConfiguration } from 'vitest/config';
import tailwindcss from '@tailwindcss/vite';
import adapter from '@sveltejs/adapter-node';
import { sveltekit } from '@sveltejs/kit/vite';
// Pure Node/TS calibration math (zero `$app`/`$env` runtime imports); housed under
// `src/lib/server/` so SvelteKit's compiler boundary blocks client-bundle imports.
import { calibrateThemeStylesheet } from './src/lib/server/theme-contrast.js';

const CONFIG_DIR = dirname(fileURLToPath(import.meta.url));
const SKELETON_THEMES_DIR = join(
	CONFIG_DIR,
	'node_modules/@skeletonlabs/skeleton/src/themes',
);
const DEFAULT_SKELETON_THEME = 'cerberus';
const SKELETON_THEME_SPECIFIER_RE = /^@skeletonlabs\/skeleton\/themes\/([a-z0-9-]+)$/;
const CSS_IMPORTER_RE =
	/\.(?:css|less|sass|scss|styl|stylus|pcss|postcss|sss)(?:$|\?)|&lang\.css\b|(?:^|[/\\])__placeholder__\.ts$/i;
const VIRTUAL_CLIENT_THEME_PREFIX = '\0bookward-calibrated-theme/client/';
const VIRTUAL_SSR_THEME_PREFIX = '\0bookward-calibrated-theme/ssr/';

export function calibratedSkeletonThemes(): Plugin {
	const cache = new Map<string, string>();
	const loadCalibratedCss = (
		theme: string,
		addWatchFile: (filePath: string) => void,
	): string => {
		const filePath = join(SKELETON_THEMES_DIR, `${theme}.css`);
		addWatchFile(filePath);
		const cached = cache.get(theme);
		if (cached !== undefined) return cached;
		const rawCss = readFileSync(filePath, 'utf8');
		const calibratedCss = calibrateThemeStylesheet(theme, rawCss);
		cache.set(theme, calibratedCss);
		return calibratedCss;
	};

	return {
		name: 'bookward-calibrated-skeleton-themes',
		enforce: 'pre',
		watchChange(id) {
			for (const theme of cache.keys()) {
				if (join(SKELETON_THEMES_DIR, `${theme}.css`) === id) {
					cache.delete(theme);
				}
			}
		},
		resolveId(source, importer, options) {
			const specMatch = source.match(SKELETON_THEME_SPECIFIER_RE);
			if (!specMatch) return null;
			const theme = specMatch[1];
			if (theme === DEFAULT_SKELETON_THEME) return null;
			if (importer && CSS_IMPORTER_RE.test(importer)) return null;
			const filePath = join(SKELETON_THEMES_DIR, `${theme}.css`);
			if (!existsSync(filePath)) return null;
			const isServer = Boolean(
				options?.ssr || this.environment?.config.consumer === 'server',
			);
			return isServer
				? `${VIRTUAL_SSR_THEME_PREFIX}${theme}.js`
				: `${VIRTUAL_CLIENT_THEME_PREFIX}${theme}.css`;
		},
		load(id) {
			if (id.startsWith(VIRTUAL_CLIENT_THEME_PREFIX) && id.endsWith('.css')) {
				const theme = id.slice(VIRTUAL_CLIENT_THEME_PREFIX.length, -'.css'.length);
				return loadCalibratedCss(theme, (filePath) => this.addWatchFile(filePath));
			}
			if (id.startsWith(VIRTUAL_SSR_THEME_PREFIX) && id.endsWith('.js')) {
				const theme = id.slice(VIRTUAL_SSR_THEME_PREFIX.length, -'.js'.length);
				const calibratedCss = loadCalibratedCss(theme, (filePath) =>
					this.addWatchFile(filePath),
				);
				return `export default ${JSON.stringify(calibratedCss)};`;
			}
			return null;
		},
	};
}

export const RUNES_SPEC_GLOB = 'src/**/*.svelte.{test,spec}.{js,ts}';
export const BROWSER_SPEC_GLOB = 'src/**/*.browser.{test,spec}.{js,ts}';
export const BROWSER_RUNES_SPEC_GLOBS = [
	'src/**/*.browser.svelte.{test,spec}.{js,ts}',
	'src/**/*.svelte.browser.{test,spec}.{js,ts}',
] as const;

// Explicit exceptions for pre-existing headless Chromium specs that do not use `.browser.`.
export const CHROMIUM_SPEC_FILES = [
	'src/lib/actions/modal-focus.spec.ts',
	'src/lib/components/BookCoverTrigger.spec.ts',
	'src/lib/components/DiscoverLoadMoreFooter.spec.ts',
	'src/lib/components/LabeledSelect.spec.ts',
	'src/lib/components/StatusRegion.spec.ts',
	'src/lib/components/aria-primitives.spec.ts',
	'src/lib/form-accessibility.spec.ts',
	'src/lib/motion.spec.ts',
	'src/lib/pending-focus.spec.ts',
	'src/lib/sticky-shell-mobile-scrollport.spec.ts',
	'src/lib/text-resize-spacing.spec.ts',
	'src/routes/api/reading-history.spec.ts',
	'src/routes/discover-continuation.spec.ts',
	'src/routes/lazy-hydration.spec.ts',
	'src/routes/page-load.spec.ts',
	'src/routes/page-slice-hydration.spec.ts',
	'src/routes/page-ssr.spec.ts',
] as const;

const RUNES_BROWSER_CONDITIONS = ['browser'];
const INLINE_SVELTE_DEPS = [/^svelte(?:$|\/)/];

export function isSvelteRunesSpecFile(specPath: string): boolean {
	return /\.svelte\.(?:browser\.)?(?:test|spec)\.[jt]s$/.test(specPath);
}

export function buildVitestProjects(
	chromiumSpecFiles: readonly string[] = CHROMIUM_SPEC_FILES,
): TestProjectConfiguration[] {
	const chromiumServerExceptions = chromiumSpecFiles.filter(
		(specPath) => !isSvelteRunesSpecFile(specPath),
	);
	const chromiumRunesExceptions = chromiumSpecFiles.filter((specPath) =>
		isSvelteRunesSpecFile(specPath),
	);

	return [
		{
			extends: './vite.config.ts',
			test: {
				name: 'server',
				environment: 'node',
				hookTimeout: 10_000,
				testTimeout: 5_000,
				include: ['src/**/*.{test,spec}.{js,ts}'],
				exclude: [
					RUNES_SPEC_GLOB,
					BROWSER_SPEC_GLOB,
					...BROWSER_RUNES_SPEC_GLOBS,
					...chromiumSpecFiles,
				],
			},
		},
		{
			extends: './vite.config.ts',
			ssr: {
				resolve: {
					conditions: RUNES_BROWSER_CONDITIONS,
				},
			},
			test: {
				name: 'runes',
				environment: 'node',
				hookTimeout: 10_000,
				testTimeout: 5_000,
				server: {
					deps: {
						inline: INLINE_SVELTE_DEPS,
					},
				},
				include: [RUNES_SPEC_GLOB],
				exclude: [...BROWSER_RUNES_SPEC_GLOBS, ...chromiumRunesExceptions],
			},
		},
		{
			extends: './vite.config.ts',
			test: {
				name: 'chromium',
				env: { TZ: 'UTC' },
				environment: 'node',
				fileParallelism: false,
				maxWorkers: 1,
				sequence: { groupOrder: 1 },
				hookTimeout: 45_000,
				testTimeout: 30_000,
				include: [BROWSER_SPEC_GLOB, ...chromiumServerExceptions],
				exclude: [...BROWSER_RUNES_SPEC_GLOBS],
			},
		},
		{
			extends: './vite.config.ts',
			ssr: {
				resolve: {
					conditions: RUNES_BROWSER_CONDITIONS,
				},
			},
			test: {
				name: 'chromium-runes',
				env: { TZ: 'UTC' },
				environment: 'node',
				fileParallelism: false,
				maxWorkers: 1,
				sequence: { groupOrder: 2 },
				hookTimeout: 45_000,
				testTimeout: 30_000,
				server: {
					deps: {
						inline: INLINE_SVELTE_DEPS,
					},
				},
				include: [...BROWSER_RUNES_SPEC_GLOBS, ...chromiumRunesExceptions],
			},
		},
	];
}

export default defineConfig({
	plugins: [
		calibratedSkeletonThemes(),
		tailwindcss(),
		sveltekit({
			compilerOptions: {
				// Force runes mode for the project, except for libraries. Can be removed in svelte 6.
				runes: ({ filename }) => filename.split(/[/\\]/).includes('node_modules') ? undefined : true
			},
			dynamicCompileOptions({ filename, environment }) {
				if (
					!filename.endsWith('.svelte') &&
					environment.config.resolve.conditions.includes('browser')
				) {
					return { generate: 'client' };
				}
			},
			adapter: adapter()
		})
	],
	test: {
		expect: { requireAssertions: true },
		projects: buildVitestProjects()
	}
});
