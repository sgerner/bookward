import { randomUUID } from 'node:crypto';
import {
	cpSync,
	existsSync,
	mkdirSync,
	mkdtempSync,
	readdirSync,
	rmSync,
	writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { build, normalizePath, type Plugin, type Rolldown } from 'vite';
import { afterEach, describe, expect, it } from 'vitest';
import {
	CdpBrowserSession,
	compileSvelteClientBundle,
	createTestBuildPlugins,
	DEFAULT_TEST_BUNDLE_CACHE_SUBDIR,
	getLucideExportRegistry,
	pruneVitestBundleCache,
	resolveTestBundleCacheDir,
	rewriteLucideModuleImports,
	VITEST_CACHE_MANIFEST_ENV_VAR,
	type SvelteCompileCacheEvent,
} from './svelte-dom-test-harness';

function collectFilesRecursive(dir: string): string[] {
	if (!existsSync(dir)) return [];
	const results: string[] = [];
	const stack = [dir];
	while (stack.length > 0) {
		const current = stack.pop()!;
		for (const entry of readdirSync(current, { withFileTypes: true })) {
			const full = join(current, entry.name);
			if (entry.isDirectory()) {
				stack.push(full);
			} else if (entry.isFile()) {
				results.push(full);
			}
		}
	}
	return results.sort();
}

describe('svelte-dom-test-harness Lucide subpath resolution and atomic bundle caching', () => {
	const tempDirs: string[] = [];
	const tempRepoFiles: string[] = [];

	afterEach(() => {
		for (const filePath of tempRepoFiles.splice(0)) {
			rmSync(filePath, { force: true });
		}
		for (const dirPath of tempDirs.splice(0)) {
			rmSync(dirPath, { recursive: true, force: true });
		}
	});

	function makeTempCacheDir(prefix = 'bookward-bundle-cache-'): string {
		const dir = mkdtempSync(join(tmpdir(), prefix));
		tempDirs.push(dir);
		return dir;
	}

	it('maps named icons, aliases, Icon, defaultAttributes, and context helpers via AST while leaving namespace imports on standard resolution', () => {
		const cacheDir = makeTempCacheDir('bookward-lucide-registry-');
		const registry = getLucideExportRegistry(process.cwd(), cacheDir);

		expect(registry.runtimeExports.get('BookOpen')?.path).toContain(
			'/node_modules/@lucide/svelte/dist/icons/book-open.svelte',
		);
		expect(registry.runtimeExports.get('LucideBookOpen')?.path).toContain(
			'/node_modules/@lucide/svelte/dist/icons/book-open.svelte',
		);
		expect(registry.runtimeExports.get('BookOpenIcon')?.path).toContain(
			'/node_modules/@lucide/svelte/dist/icons/book-open.svelte',
		);
		expect(registry.runtimeExports.get('SortAsc')?.path).toContain(
			'/node_modules/@lucide/svelte/dist/icons/arrow-up-narrow-wide.svelte',
		);
		expect(registry.runtimeExports.get('Icon')).toEqual({
			path: expect.stringContaining('/node_modules/@lucide/svelte/dist/Icon.svelte'),
			imported: 'default',
		});
		expect(registry.runtimeExports.get('defaultAttributes')).toEqual({
			path: expect.stringContaining(
				'/node_modules/@lucide/svelte/dist/utils/defaultAttributes.js',
			),
			imported: 'default',
		});
		expect(registry.runtimeExports.get('setLucideProps')).toEqual({
			path: expect.stringContaining('/node_modules/@lucide/svelte/dist/context.js'),
			imported: 'setLucideProps',
		});
		expect(registry.runtimeExports.get('getLucideContext')).toEqual({
			path: expect.stringContaining('/node_modules/@lucide/svelte/dist/context.js'),
			imported: 'getLucideContext',
		});
		expect(registry.runtimeExports.has('icons')).toBe(false);
		expect(registry.typeExports.has('IconProps')).toBe(true);

		const sampleSource = [
			`// import { BookOpen } from '@lucide/svelte';`,
			`const literal = "import { Sparkles } from '@lucide/svelte'";`,
			`import {`,
			`  BookOpen,`,
			`  ArrowRight as NextArrow,`,
			`  SortAsc,`,
			`  LucideSparkles,`,
			`  CheckIcon,`,
			`  Icon as BaseIcon,`,
			`  defaultAttributes,`,
			`  setLucideProps as configureLucide,`,
			`  getLucideContext,`,
			`  type IconProps,`,
			`  LucideIconNode,`,
			`} from '@lucide/svelte';`,
			`import * as FullLucide from '@lucide/svelte';`,
			`import { RefreshCw, icons } from '@lucide/svelte/icons';`,
			`export { BookOpen as ExportedBook, setLucideProps as exportSetProps } from '@lucide/svelte';`,
			`export * as ReexportedNamespace from '@lucide/svelte';`,
			`console.log(literal, BookOpen, NextArrow, SortAsc, LucideSparkles, CheckIcon, BaseIcon, defaultAttributes, configureLucide, getLucideContext, FullLucide, RefreshCw, icons);`,
		].join('\n');

		const rewritten = rewriteLucideModuleImports(
			sampleSource,
			'/virtual/sample-module.ts',
			registry,
		);
		expect(rewritten).not.toBeNull();
		expect(rewritten!.split('\n').length).toBe(sampleSource.split('\n').length);

		// Comments, string literals, and namespace imports stay untouched
		expect(rewritten).toContain(`// import { BookOpen } from '@lucide/svelte';`);
		expect(rewritten).toContain(`const literal = "import { Sparkles } from '@lucide/svelte'";`);
		expect(rewritten).toContain(`import * as FullLucide from '@lucide/svelte';`);
		expect(rewritten).toContain(`export * as ReexportedNamespace from '@lucide/svelte';`);
		expect(rewritten).toContain(`import { icons } from "@lucide/svelte/icons";`);

		// Named icons, aliases, Icon, defaultAttributes, and context helpers map directly
		expect(rewritten).toContain('icons/book-open.svelte');
		expect(rewritten).toContain('import NextArrow from');
		expect(rewritten).toContain('icons/arrow-up-narrow-wide.svelte');
		expect(rewritten).toContain('icons/sparkles.svelte');
		expect(rewritten).toContain('icons/check.svelte');
		expect(rewritten).toContain('import BaseIcon from');
		expect(rewritten).toContain('dist/Icon.svelte');
		expect(rewritten).toContain('dist/utils/defaultAttributes.js');
		expect(rewritten).toContain('import { setLucideProps as configureLucide } from');
		expect(rewritten).toContain('import { getLucideContext } from');
		expect(rewritten).toContain('export { default as ExportedBook } from');
		expect(rewritten).toContain('export { setLucideProps as exportSetProps } from');
		expect(rewritten).not.toContain('IconProps');
		expect(rewritten).not.toContain('LucideIconNode');

		// Hydrates cleanly from disk into another cache directory copy
		const copiedCacheDir = makeTempCacheDir('bookward-lucide-registry-copy-');
		cpSync(cacheDir, copiedCacheDir, { recursive: true });
		const hydratedRegistry = getLucideExportRegistry(process.cwd(), copiedCacheDir);
		expect(hydratedRegistry.runtimeExports.get('SortAsc')).toEqual(
			registry.runtimeExports.get('SortAsc'),
		);
	});

	it('avoids @lucide/svelte barrel traversal during Vite builds while leaving namespace imports on standard resolution', async () => {
		const cacheDir = makeTempCacheDir('bookward-lucide-build-');
		const virtualEntry = '\0virtual:lucide-subpath-entry.js';
		const virtualPlugin: Plugin = {
			name: 'virtual-lucide-subpath-test',
			enforce: 'pre',
			resolveId(id) {
				if (id === 'virtual:lucide-subpath-entry.js') return virtualEntry;
				return null;
			},
			load(id) {
				if (id === virtualEntry) {
					return `
						import {
							BookOpen,
							SortAsc,
							LucideSparkles,
							CheckIcon,
							Icon,
							defaultAttributes,
							setLucideProps,
							getLucideContext,
						} from '@lucide/svelte';
						window.__lucideCheck = {
							BookOpen,
							SortAsc,
							LucideSparkles,
							CheckIcon,
							Icon,
							defaultAttributes,
							setLucideProps,
							getLucideContext,
						};
					`;
				}
				return null;
			},
		};

		const result = await build({
			root: process.cwd(),
			configFile: false,
			logLevel: 'silent',
			plugins: [
				virtualPlugin,
				...createTestBuildPlugins({ rootDir: process.cwd(), cacheDir }),
			],
			resolve: {
				conditions: ['browser', 'import', 'module', 'default'],
			},
			build: {
				write: false,
				minify: false,
				target: 'esnext',
				rolldownOptions: {
					input: 'virtual:lucide-subpath-entry.js',
					output: { format: 'es' },
				},
			},
		});

		const outputs = Array.isArray(result) ? result : [result];
		const moduleIds = outputs.flatMap((out) =>
			'output' in out
				? out.output.flatMap((item) =>
						item.type === 'chunk'
							? (item as Rolldown.OutputChunk).moduleIds.map((m) => normalizePath(m))
							: [],
					)
				: [],
		);
		const lucideModules = moduleIds.filter((id) =>
			id.includes('/node_modules/@lucide/svelte/'),
		);

		expect(lucideModules.length).toBeGreaterThan(0);
		expect(lucideModules.length).toBeLessThan(20);
		expect(lucideModules.some((id) => id.endsWith('/lucide-svelte.js'))).toBe(false);
		expect(lucideModules.some((id) => id.endsWith('/icons/index.js'))).toBe(false);
		expect(lucideModules.some((id) => id.endsWith('/aliases/index.js'))).toBe(false);
		expect(lucideModules.some((id) => id.endsWith('/aliases/prefixed.js'))).toBe(false);
		expect(lucideModules.some((id) => id.endsWith('/aliases/suffixed.js'))).toBe(false);
	});

	it('persists Svelte component and module transforms atomically, recovers from corrupt entries, and preserves styles in headless Chromium', async () => {
		const coldCacheDir = makeTempCacheDir('bookward-transform-cold-');
		const coldEvents: SvelteCompileCacheEvent[] = [];

		const buildCustomBundle = async (
			cacheDir: string,
			events: SvelteCompileCacheEvent[],
			badgeColor = 'rgb(21, 94, 117)',
		) => {
			const virtualEntry = '\0virtual:styled-cache-entry.svelte.js';
			const virtualComp = join(process.cwd(), 'src/lib/components/__VirtCachedCard.svelte');
			const virtualPlugin: Plugin = {
				name: 'virtual-styled-cache-spec',
				enforce: 'pre',
				resolveId(id) {
					if (id === 'virtual:styled-cache-entry.svelte.js') return virtualEntry;
					if (id === 'virtual:CachedCard.svelte') return virtualComp;
					return null;
				},
				load(id) {
					if (id === virtualEntry) {
						return `
							import { flushSync, mount } from 'svelte';
							import CachedCard from 'virtual:CachedCard.svelte';

							const model = $state({ count: 3 });
							window.__incrementCount = () => {
								flushSync(() => {
									model.count += 1;
								});
							};
							mount(CachedCard, {
								target: document.getElementById('app'),
								props: { model },
							});
						`;
					}
					if (id === virtualComp) {
						return `
							<script lang="ts">
								import { BookOpen, setLucideProps } from '@lucide/svelte';
								let { model }: { model: { count: number } } = $props();
								setLucideProps({ size: 18 });
							</script>
							<article class="cached-card">
								<BookOpen aria-label="Book icon" />
								<span class="cached-badge">Count: {model.count}</span>
							</article>
							<style>
								.cached-card {
									border-top: 3px solid rgb(15, 23, 42);
								}
								.cached-badge {
									color: ${badgeColor};
									font-weight: 700;
								}
							</style>
						`;
					}
					return null;
				},
			};

			const result = await build({
				root: process.cwd(),
				configFile: false,
				logLevel: 'silent',
				plugins: [
					virtualPlugin,
					...createTestBuildPlugins({
						rootDir: process.cwd(),
						cacheDir,
						onSvelteCompile: (ev) => events.push(ev),
					}),
				],
				resolve: {
					conditions: ['browser', 'import', 'module', 'default'],
				},
				build: {
					write: false,
					minify: false,
					cssCodeSplit: false,
					target: 'esnext',
					rolldownOptions: {
						input: 'virtual:styled-cache-entry.svelte.js',
						output: { format: 'iife', name: '__CachedCardTest' },
					},
				},
			});

			const outputs = Array.isArray(result) ? result : [result];
			let js = '';
			let css = '';
			for (const out of outputs) {
				if (!('output' in out)) continue;
				for (const chunk of out.output) {
					if (chunk.type === 'chunk') js += `${chunk.code}\n`;
					else if (chunk.fileName.endsWith('.css')) css += `${String(chunk.source)}\n`;
				}
			}
			return { js, css };
		};

		const coldBundle = await buildCustomBundle(coldCacheDir, coldEvents);
		expect(coldEvents.length).toBeGreaterThanOrEqual(4);
		expect(coldEvents.every((ev) => !ev.cached)).toBe(true);
		expect(coldEvents.some((ev) => ev.kind === 'compile')).toBe(true);
		expect(coldEvents.some((ev) => ev.kind === 'compile-module')).toBe(true);

		const transformFiles = collectFilesRecursive(join(coldCacheDir, 'transforms'));
		expect(transformFiles.length).toBe(coldEvents.length);
		expect(transformFiles.every((f) => !f.endsWith('.tmp'))).toBe(true);

		// Copy disk cache to a fresh directory to exercise cross-worker cold-memory disk hits
		const diskOnlyCacheDir = makeTempCacheDir('bookward-transform-disk-warm-');
		cpSync(coldCacheDir, diskOnlyCacheDir, { recursive: true });
		const warmEvents: SvelteCompileCacheEvent[] = [];
		const warmBundle = await buildCustomBundle(diskOnlyCacheDir, warmEvents);

		expect(warmEvents.length).toBe(coldEvents.length);
		expect(warmEvents.every((ev) => ev.cached)).toBe(true);
		expect(warmBundle.js).toBe(coldBundle.js);
		expect(warmBundle.css).toBe(coldBundle.css);

		// Changing component source invalidates only the edited component transform
		const editedEvents: SvelteCompileCacheEvent[] = [];
		const editedBundle = await buildCustomBundle(
			diskOnlyCacheDir,
			editedEvents,
			'rgb(180, 83, 9)',
		);
		const recompiled = editedEvents.filter((ev) => !ev.cached);
		const reused = editedEvents.filter((ev) => ev.cached);
		expect(recompiled).toHaveLength(1);
		expect(recompiled[0].id).toContain('__VirtCachedCard.svelte');
		expect(reused.length).toBeGreaterThanOrEqual(3);
		expect(editedBundle.css).toContain('rgb(180, 83, 9)');

		// Corrupting a disk entry falls back cleanly to recompilation and repairs the file
		const corruptCacheDir = makeTempCacheDir('bookward-transform-corrupt-');
		cpSync(coldCacheDir, corruptCacheDir, { recursive: true });
		const corruptTargets = collectFilesRecursive(join(corruptCacheDir, 'transforms'));
		writeFileSync(corruptTargets[0], '{truncated-json', 'utf8');
		const recoveryEvents: SvelteCompileCacheEvent[] = [];
		const recoveredBundle = await buildCustomBundle(corruptCacheDir, recoveryEvents);
		expect(recoveryEvents.filter((ev) => !ev.cached)).toHaveLength(1);
		expect(recoveredBundle.css).toBe(coldBundle.css);

		// Verify warm cached bundle styles, icons, context props, and runes reactivity in Chromium
		const browser = await CdpBrowserSession.launch({ width: 800, height: 600 });
		try {
			await browser.loadBundle(warmBundle);
			const domState = await browser.evaluate<{
				textBefore: string;
				textAfter: string;
				badgeColor: string;
				borderTopWidth: string;
				svgWidth: string | null;
			}>(`(() => {
				const badge = document.querySelector('.cached-badge');
				const card = document.querySelector('.cached-card');
				const svg = document.querySelector('svg[aria-label="Book icon"]');
				const textBefore = badge?.textContent ?? '';
				window.__incrementCount();
				const textAfter = badge?.textContent ?? '';
				return {
					textBefore,
					textAfter,
					badgeColor: badge ? getComputedStyle(badge).color : '',
					borderTopWidth: card ? getComputedStyle(card).borderTopWidth : '',
					svgWidth: svg ? svg.getAttribute('width') : null,
				};
			})()`);

			expect(domState).toEqual({
				textBefore: 'Count: 3',
				textAfter: 'Count: 4',
				badgeColor: 'rgb(21, 94, 117)',
				borderTopWidth: '3px',
				svgWidth: '18',
			});
		} finally {
			await browser.close();
		}
	});

	it('caches assembled client bundles in compileSvelteClientBundle and invalidates when virtual files, options, or resolved disk inputs change', async () => {
		expect(resolveTestBundleCacheDir('/repo/root')).toBe(
			join('/repo/root', DEFAULT_TEST_BUNDLE_CACHE_SUBDIR),
		);

		const probeName = `__tmp_bundle_cache_probe_${randomUUID().slice(0, 8)}.ts`;
		const probeAbsPath = join(process.cwd(), 'src/lib', probeName);
		tempRepoFiles.push(probeAbsPath);
		writeFileSync(probeAbsPath, `export const PROBE_LABEL = 'alpha-v1';\n`, 'utf8');

		const cacheDir = makeTempCacheDir('bookward-assembled-bundle-');
		const bundleEvents: boolean[] = [];

		const buildProbeBundle = (
			targetCacheDir: string,
			greeting = 'Hello',
			includeTailwind = false,
		) =>
			compileSvelteClientBundle({
				cacheDir: targetCacheDir,
				includeTailwindAndLayoutCss: includeTailwind,
				onBundleCache: ({ cached }) => bundleEvents.push(cached),
				entryFile: 'src/lib/__virtual_bundle_cache_entry.ts',
				files: {
					'src/lib/__virtual_bundle_cache_entry.ts': `
						import { PROBE_LABEL } from './${probeName}';
						window.__probeSummary = '${greeting}:' + PROBE_LABEL;
					`,
				},
			});

		const first = await buildProbeBundle(cacheDir);
		expect(first.js).toContain('Hello:');
		expect(first.js).toContain('alpha-v1');
		expect(bundleEvents).toEqual([false]);

		// In-process repeat hit
		const second = await buildProbeBundle(cacheDir);
		expect(second).toEqual(first);
		expect(bundleEvents).toEqual([false, true]);

		// Cross-worker disk hit via copied cache directory
		const worker2CacheDir = makeTempCacheDir('bookward-assembled-bundle-worker2-');
		cpSync(cacheDir, worker2CacheDir, { recursive: true });
		const third = await buildProbeBundle(worker2CacheDir);
		expect(third).toEqual(first);
		expect(bundleEvents).toEqual([false, true, true]);

		const bundleFiles = collectFilesRecursive(join(cacheDir, 'bundles'));
		expect(bundleFiles).toHaveLength(1);
		expect(bundleFiles.every((f) => !f.endsWith('.tmp'))).toBe(true);

		// Virtual file edit invalidates assembled bundle cache
		const virtualEdited = await buildProbeBundle(worker2CacheDir, 'Updated');
		expect(virtualEdited.js).toContain('Updated:');
		expect(bundleEvents).toEqual([false, true, true, false]);

		// Compiler/CSS option change invalidates assembled bundle cache
		await buildProbeBundle(worker2CacheDir, 'Hello', true);
		expect(bundleEvents).toEqual([false, true, true, false, false]);

		// Resolved on-disk source edit invalidates assembled bundle cache
		writeFileSync(probeAbsPath, `export const PROBE_LABEL = 'beta-v2';\n`, 'utf8');
		const diskEdited = await buildProbeBundle(worker2CacheDir, 'Hello', false);
		expect(diskEdited.js).toContain('beta-v2');
		expect(diskEdited.js).not.toContain('alpha-v1');
		expect(bundleEvents).toEqual([false, true, true, false, false, false]);

		// Deleting a resolved on-disk input invalidates the cached bundle instead of serving stale JS
		rmSync(probeAbsPath, { force: true });
		await expect(buildProbeBundle(worker2CacheDir, 'Hello', false)).rejects.toThrow();
	});

	it('prunes unreferenced bundles, transforms, and lucide registries while retaining active entries and removing empty shard directories', async () => {
		const cacheDir = makeTempCacheDir('bookward-prune-cache-');
		const manifestDir = makeTempCacheDir('bookward-prune-manifest-');
		const outsideDir = makeTempCacheDir('bookward-prune-outside-');
		const manifestPath = join(manifestDir, 'active-cache-files.txt');
		const outsideSentinel = join(outsideDir, 'must-not-delete.json');
		writeFileSync(outsideSentinel, '{"keep":true}\n', 'utf8');

		// Seed stale entries across bundles/, transforms/, and lucide-exports-*.json
		const staleBundleShard = join(cacheDir, 'bundles', 'zz');
		const staleTransformShard = join(cacheDir, 'transforms', 'yy');
		mkdirSync(staleBundleShard, { recursive: true });
		mkdirSync(staleTransformShard, { recursive: true });
		const staleBundleFile = join(staleBundleShard, 'zz-obsolete-bundle.json');
		const staleTransformFile = join(staleTransformShard, 'yy-obsolete-transform.json');
		const staleLucideFile = join(cacheDir, 'lucide-exports-obsolete.json');
		writeFileSync(staleBundleFile, '{}', 'utf8');
		writeFileSync(staleTransformFile, '{}', 'utf8');
		writeFileSync(staleLucideFile, '{}', 'utf8');

		const probeName = `__tmp_prune_probe_${randomUUID().slice(0, 8)}.svelte`;
		const probeAbsPath = join(process.cwd(), 'src/lib/components', probeName);
		tempRepoFiles.push(probeAbsPath);
		writeFileSync(
			probeAbsPath,
			`<script lang="ts">import { BookOpen } from '@lucide/svelte'; let { label = 'ok' }: { label?: string } = $props();</script><p><BookOpen />{label}</p>\n`,
			'utf8',
		);

		const previousManifestEnv = process.env[VITEST_CACHE_MANIFEST_ENV_VAR];
		try {
			// Targeted local run (manifest env unset) does not prune unrelated entries
			delete process.env[VITEST_CACHE_MANIFEST_ENV_VAR];
			expect(pruneVitestBundleCache({ cacheDir })).toEqual({
				cacheDir,
				manifestPath: null,
				pruned: false,
				keptFiles: 0,
				deletedFiles: 0,
				removedDirs: 0,
			});
			expect(existsSync(staleBundleFile)).toBe(true);
			expect(existsSync(staleTransformFile)).toBe(true);
			expect(existsSync(staleLucideFile)).toBe(true);

			// Full tracked run records lucide registry, transforms, and assembled bundle entries
			process.env[VITEST_CACHE_MANIFEST_ENV_VAR] = manifestPath;
			await compileSvelteClientBundle({
				cacheDir,
				entryFile: 'src/lib/components/__virtual_prune_entry.ts',
				files: {
					'src/lib/components/__virtual_prune_entry.ts': `
						import { mount } from 'svelte';
						import Probe from './${probeName}';
						mount(Probe, { target: document.getElementById('app')!, props: { label: 'active' } });
					`,
				},
			});

			// Also append out-of-cache and nonexistent paths to ensure pruning ignores them safely
			writeFileSync(
				manifestPath,
				`${outsideSentinel}\n${join(cacheDir, 'bundles/00/does-not-exist.json')}\n`,
				{ encoding: 'utf8', flag: 'a' },
			);

			const activeBeforePrune = collectFilesRecursive(cacheDir).filter(
				(file) =>
					file !== staleBundleFile &&
					file !== staleTransformFile &&
					file !== staleLucideFile,
			);
			expect(activeBeforePrune.some((f) => f.includes('/bundles/'))).toBe(true);
			expect(activeBeforePrune.some((f) => f.includes('/transforms/'))).toBe(true);
			expect(activeBeforePrune.some((f) => f.includes('/lucide-exports-'))).toBe(true);

			const result = pruneVitestBundleCache({ cacheDir });
			expect(result.pruned).toBe(true);
			expect(result.deletedFiles).toBe(3);
			expect(result.keptFiles).toBe(activeBeforePrune.length);
			expect(result.removedDirs).toBeGreaterThanOrEqual(2);

			// Stale entries and empty shard directories are removed; manifest is cleaned up
			expect(existsSync(staleBundleFile)).toBe(false);
			expect(existsSync(staleTransformFile)).toBe(false);
			expect(existsSync(staleLucideFile)).toBe(false);
			expect(existsSync(staleBundleShard)).toBe(false);
			expect(existsSync(staleTransformShard)).toBe(false);
			expect(existsSync(manifestPath)).toBe(false);

			// Active entries and out-of-cache sentinel remain intact
			expect(collectFilesRecursive(cacheDir)).toEqual(activeBeforePrune);
			expect(existsSync(outsideSentinel)).toBe(true);

			// Missing manifest is a safe no-op and never wipes the cache
			const missingResult = pruneVitestBundleCache({
				cacheDir,
				manifestPath: join(manifestDir, 'missing-manifest.txt'),
			});
			expect(missingResult.pruned).toBe(false);
			expect(collectFilesRecursive(cacheDir)).toEqual(activeBeforePrune);
		} finally {
			if (previousManifestEnv === undefined) {
				delete process.env[VITEST_CACHE_MANIFEST_ENV_VAR];
			} else {
				process.env[VITEST_CACHE_MANIFEST_ENV_VAR] = previousManifestEnv;
			}
		}
	});
});
