import { spawnSync } from 'node:child_process';
import {
	cpSync,
	existsSync,
	mkdirSync,
	mkdtempSync,
	readdirSync,
	readFileSync,
	rmSync,
	symlinkSync,
	writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import type { TestProjectInlineConfiguration } from 'vitest/config';
import {
	buildVitestProjects,
	discoverChromiumSpecFiles,
	isSvelteRunesSpecFile,
} from '../../vite.config';

const REPO_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const VITEST_CLI_PATH = join(REPO_ROOT, 'node_modules/vitest/vitest.mjs');
const EXACT_SEMVER_RE = /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$/;
const SPEC_SUFFIXES = ['.spec.ts', '.spec.js', '.test.ts', '.test.js'] as const;

function toPosix(filePath: string): string {
	return sep === '/' ? filePath : filePath.split(sep).join('/');
}

function collectRepoSpecFiles(rootDir: string): string[] {
	const srcDir = join(rootDir, 'src');
	const found: string[] = [];
	const stack = [srcDir];
	while (stack.length > 0) {
		const dir = stack.pop()!;
		for (const entry of readdirSync(dir, { withFileTypes: true })) {
			const fullPath = join(dir, entry.name);
			if (entry.isDirectory()) {
				stack.push(fullPath);
			} else if (
				entry.isFile() &&
				SPEC_SUFFIXES.some((suffix) => entry.name.endsWith(suffix))
			) {
				found.push(toPosix(relative(rootDir, fullPath)));
			}
		}
	}
	return found.sort();
}

function matchesProjectPattern(specRelPath: string, pattern: string): boolean {
	if (pattern === 'src/**/*.{test,spec}.{js,ts}') {
		return (
			specRelPath.startsWith('src/') &&
			SPEC_SUFFIXES.some((suffix) => specRelPath.endsWith(suffix))
		);
	}
	if (pattern === 'src/**/*.svelte.{test,spec}.{js,ts}') {
		return specRelPath.startsWith('src/') && isSvelteRunesSpecFile(specRelPath);
	}
	return specRelPath === pattern;
}

function matchingProjectNamesForSpec(
	specRelPath: string,
	projects: readonly TestProjectInlineConfiguration[],
): string[] {
	const matched: string[] = [];
	for (const project of projects) {
		const include = project.test?.include ?? [];
		const exclude = project.test?.exclude ?? [];
		const isIncluded = include.some((pattern) => matchesProjectPattern(specRelPath, pattern));
		const isExcluded = exclude.some((pattern) => matchesProjectPattern(specRelPath, pattern));
		if (isIncluded && !isExcluded) {
			const name = project.test?.name;
			matched.push(typeof name === 'string' ? name : (name?.label ?? 'unnamed'));
		}
	}
	return matched;
}

function writeFiles(rootDir: string, files: Record<string, string>): void {
	for (const [relPath, contents] of Object.entries(files)) {
		const fullPath = join(rootDir, relPath);
		mkdirSync(dirname(fullPath), { recursive: true });
		writeFileSync(fullPath, contents, 'utf8');
	}
}

function createIsolatedVitestWorkspace(extraFiles: Record<string, string>): string {
	const sandbox = mkdtempSync(join(tmpdir(), 'bookward-vitest-projects-'));
	symlinkSync(join(REPO_ROOT, 'node_modules'), join(sandbox, 'node_modules'), 'dir');
	for (const relPath of [
		'package.json',
		'tsconfig.json',
		'vite.config.ts',
		'src/app.html',
		'src/lib/server/theme-contrast.ts',
	]) {
		const dest = join(sandbox, relPath);
		mkdirSync(dirname(dest), { recursive: true });
		cpSync(join(REPO_ROOT, relPath), dest);
	}
	writeFiles(sandbox, {
		'src/lib/test-chrome.ts': `export function resolveChromeBinary(): string { return '/stub/chrome'; }\n`,
		'src/lib/components/svelte-dom-test-harness.ts': `import { resolveChromeBinary } from '../test-chrome.js';\nexport class CdpBrowserSession { readonly binary = resolveChromeBinary(); }\n`,
		...extraFiles,
	});
	return sandbox;
}

function runVitestInWorkspace(
	workspaceDir: string,
	extraArgs: readonly string[] = [],
	cwd: string = workspaceDir,
) {
	return spawnSync(
		process.execPath,
		[VITEST_CLI_PATH, 'run', '--root', workspaceDir, ...extraArgs],
		{
			cwd,
			encoding: 'utf8',
			env: {
				...process.env,
				CI: 'true',
				NO_COLOR: '1',
				DBUS_SESSION_BUS_ADDRESS: '/dev/null',
				DBUS_SYSTEM_BUS_ADDRESS: '/dev/null',
			},
		},
	);
}

describe('Vitest project routing and dependency pinning', () => {
	it('pins vitest and every root dependency in package.json and package-lock.json to exact semver versions', () => {
		const packageJson = JSON.parse(readFileSync(join(REPO_ROOT, 'package.json'), 'utf8')) as {
			dependencies?: Record<string, string>;
			devDependencies?: Record<string, string>;
		};
		const packageLock = JSON.parse(
			readFileSync(join(REPO_ROOT, 'package-lock.json'), 'utf8'),
		) as {
			packages?: Record<
				string,
				{
					version?: string;
					dependencies?: Record<string, string>;
					devDependencies?: Record<string, string>;
				}
			>;
		};

		expect(packageJson.devDependencies?.vitest).toBe('5.1.2');
		expect(packageLock.packages?.['']?.devDependencies?.vitest).toBe('5.1.2');
		expect(packageLock.packages?.['node_modules/vitest']?.version).toBe('5.1.2');

		const allDeclared = {
			...(packageJson.dependencies ?? {}),
			...(packageJson.devDependencies ?? {}),
		};
		expect(Object.keys(allDeclared).length).toBeGreaterThanOrEqual(15);

		for (const [pkgName, versionSpec] of Object.entries(allDeclared)) {
			expect(
				EXACT_SEMVER_RE.test(versionSpec),
				`${pkgName} must use an exact semver pin, got ${JSON.stringify(versionSpec)}`,
			).toBe(true);
			const lockedDeclared =
				packageLock.packages?.['']?.dependencies?.[pkgName] ??
				packageLock.packages?.['']?.devDependencies?.[pkgName];
			expect(lockedDeclared, `${pkgName} lockfile root spec`).toBe(versionSpec);
			expect(packageLock.packages?.[`node_modules/${pkgName}`]?.version).toBe(versionSpec);
		}
	});

	it('routes every spec file in src/ to exactly one Vitest project and ignores fixture strings in guardrail tests', () => {
		const repoSpecFiles = collectRepoSpecFiles(REPO_ROOT);
		expect(repoSpecFiles.length).toBeGreaterThan(50);

		const discoveredChromium = discoverChromiumSpecFiles(REPO_ROOT);
		expect(discoveredChromium.length).toBeGreaterThanOrEqual(13);
		expect(discoveredChromium).toEqual([...discoveredChromium].sort());
		expect(new Set(discoveredChromium).size).toBe(discoveredChromium.length);

		for (const chromiumSpec of discoveredChromium) {
			expect(
				existsSync(join(REPO_ROOT, chromiumSpec)),
				`discovered Chromium spec should exist: ${chromiumSpec}`,
			).toBe(true);
		}

		expect(discoveredChromium).toEqual(
			expect.arrayContaining([
				'src/lib/actions/modal-focus.spec.ts',
				'src/lib/components/aria-primitives.spec.ts',
				'src/lib/form-accessibility.spec.ts',
				'src/lib/motion.spec.ts',
				'src/routes/page-load.spec.ts',
			]),
		);
		expect(discoveredChromium).not.toContain('src/lib/vitest-projects.spec.ts');

		const projects = buildVitestProjects(
			discoveredChromium,
		) as TestProjectInlineConfiguration[];
		for (const specRelPath of repoSpecFiles) {
			const matchedProjects = matchingProjectNamesForSpec(specRelPath, projects);
			expect(
				matchedProjects,
				`${specRelPath} must match exactly one Vitest project`,
			).toHaveLength(1);
		}
		expect(matchingProjectNamesForSpec('src/lib/vitest-projects.spec.ts', projects)).toEqual([
			'server',
		]);
	});

	it('discovers direct, transitive, #lib, re-export, dynamic, and cyclic browser imports while ignoring comments, strings, regexes, and type-only imports', () => {
		const fixtureDir = mkdtempSync(join(tmpdir(), 'bookward-discover-specs-'));
		try {
			writeFiles(fixtureDir, {
				'src/lib/test-chrome.ts': `export function spawnIsolatedChrome() {}\nexport type ChromeOpts = { bin?: string };\n`,
				'src/lib/components/svelte-dom-test-harness.ts': `import { spawnIsolatedChrome } from '../test-chrome';\nexport class CdpBrowserSession { run() { return spawnIsolatedChrome(); } }\n`,
				'src/lib/index.ts': `export { CdpBrowserSession } from './components/svelte-dom-test-harness.js';\n`,
				'src/lib/helpers/hop-b.ts': `export * from '#lib/test-chrome.js';\n`,
				'src/lib/helpers/hop-a.svelte.ts': `import { spawnIsolatedChrome } from './hop-b';\nexport const launch = () => spawnIsolatedChrome();\n`,
				'src/lib/helpers/cycle-1.ts': `import { step2 } from './cycle-2';\nexport const step1 = () => step2();\n`,
				'src/lib/helpers/cycle-2.ts': `import { step1 } from './cycle-1';\nimport { CdpBrowserSession } from '../components/svelte-dom-test-harness';\nexport const step2 = () => ({ step1, CdpBrowserSession });\n`,
				'src/lib/helpers/type-only-helper.ts': `export type { ChromeOpts } from '../test-chrome';\nexport const pureValue = 42;\n`,
				'src/lib/direct-chrome.spec.ts': `import { spawnIsolatedChrome } from './test-chrome';\nspawnIsolatedChrome();\n`,
				'src/lib/transitive-hop.spec.ts': `import { launch } from './helpers/hop-a.svelte';\nlaunch();\n`,
				'src/lib/barrel-import.spec.ts': `import { CdpBrowserSession } from '#lib';\nnew CdpBrowserSession();\n`,
				'src/lib/dynamic-import.spec.ts': `const load = () => import('#lib/components/svelte-dom-test-harness.js');\nvoid load;\n`,
				'src/lib/cyclic-browser.svelte.spec.ts': `import { step1 } from './helpers/cycle-1.js';\nvoid step1;\n`,
				'src/lib/pure-runes.svelte.spec.ts': `const count = $state(1);\nvoid count;\n`,
				'src/lib/guardrail-ignore.spec.ts': [
					`// import { spawnIsolatedChrome } from './test-chrome';`,
					`/* import { CdpBrowserSession } from '#lib/components/svelte-dom-test-harness.js'; */`,
					`import type { ChromeOpts } from './test-chrome';`,
					`import { type ChromeOpts as Opts } from '#lib/test-chrome.js';`,
					`import { pureValue } from './helpers/type-only-helper';`,
					`type HarnessModule = typeof import('./components/svelte-dom-test-harness');`,
					`type InlineOpts = import('./test-chrome').ChromeOpts;`,
					`const literalSingle = "import { spawnIsolatedChrome } from './test-chrome';";`,
					`const literalTemplate = \`import { CdpBrowserSession } from '\${String('#lib')}/components/svelte-dom-test-harness.js';\`;`,
					`const matcher = /import\\s+\\{\\s*spawnIsolatedChrome\\s*\\}\\s+from\\s+['"]#lib\\/test-chrome['"]/g;`,
					`if (pureValue > 0) /import \\{ CdpBrowserSession \\} from '#lib\\/components\\/svelte-dom-test-harness\\.js'/.test(literalSingle);`,
					`void [pureValue, literalSingle, literalTemplate, matcher];`,
					`export type { Opts, HarnessModule, InlineOpts };`,
				].join('\n'),
			});

			const discovered = discoverChromiumSpecFiles(fixtureDir);
			expect(discovered).toEqual([
				'src/lib/barrel-import.spec.ts',
				'src/lib/cyclic-browser.svelte.spec.ts',
				'src/lib/direct-chrome.spec.ts',
				'src/lib/dynamic-import.spec.ts',
				'src/lib/transitive-hop.spec.ts',
			]);

			const allProjects = buildVitestProjects(discovered) as TestProjectInlineConfiguration[];
			expect(allProjects.map((p) => p.test?.name)).toEqual([
				'server',
				'runes',
				'chromium',
				'chromium-runes',
			]);
			expect(
				matchingProjectNamesForSpec('src/lib/guardrail-ignore.spec.ts', allProjects),
			).toEqual(['server']);
			expect(
				matchingProjectNamesForSpec('src/lib/pure-runes.svelte.spec.ts', allProjects),
			).toEqual(['runes']);
			expect(
				matchingProjectNamesForSpec('src/lib/cyclic-browser.svelte.spec.ts', allProjects),
			).toEqual(['chromium-runes']);
			expect(
				matchingProjectNamesForSpec('src/lib/transitive-hop.spec.ts', allProjects),
			).toEqual(['chromium']);

			const emptyBrowserProjects = buildVitestProjects(
				[],
			) as TestProjectInlineConfiguration[];
			expect(emptyBrowserProjects.map((p) => p.test?.name)).toEqual(['server', 'runes']);

			const runesOnlyBrowserProjects = buildVitestProjects([
				'src/lib/cyclic-browser.svelte.spec.ts',
			]) as TestProjectInlineConfiguration[];
			expect(runesOnlyBrowserProjects.map((p) => p.test?.name)).toEqual([
				'server',
				'runes',
				'chromium-runes',
			]);
		} finally {
			rmSync(fixtureDir, { recursive: true, force: true });
		}
	});

	it(
		'compiles .svelte.{js,ts} and .svelte.spec.ts with client runes reactivity ($effect and flushSync) while keeping .svelte SSR working',
		{ timeout: 45_000 },
		() => {
			const workspace = createIsolatedVitestWorkspace({
				'src/lib/Greeting.svelte': `<script lang="ts">\n\tlet { label }: { label: string } = $props();\n</script>\n<p>{label}</p>\n`,
				'src/lib/counter.svelte.ts': [
					`export function createCounter(initial = 0) {`,
					`\tlet value = $state(initial);`,
					`\tconst doubled = $derived(value * 2);`,
					`\treturn {`,
					`\t\tget value() { return value; },`,
					`\t\tget doubled() { return doubled; },`,
					`\t\tincrement() { value += 1; },`,
					`\t};`,
					`}`,
				].join('\n'),
				'src/lib/counter.svelte.spec.ts': [
					`import { flushSync } from 'svelte';`,
					`import { render } from 'svelte/server';`,
					`import { describe, expect, it } from 'vitest';`,
					`import Greeting from './Greeting.svelte';`,
					`import { createCounter } from './counter.svelte.js';`,
					`describe('runes client reactivity + SSR component interop', () => {`,
					`\tit('runs $effect synchronously under flushSync and renders .svelte on the server', () => {`,
					`\t\tconst counter = createCounter(2);`,
					`\t\tconst observed: number[] = [];`,
					`\t\tconst cleanup = $effect.root(() => {`,
					`\t\t\t$effect(() => {`,
					`\t\t\t\tobserved.push(counter.doubled);`,
					`\t\t\t});`,
					`\t\t});`,
					`\t\ttry {`,
					`\t\t\tflushSync();`,
					`\t\t\texpect(observed).toEqual([4]);`,
					`\t\t\tflushSync(() => {`,
					`\t\t\t\tcounter.increment();`,
					`\t\t\t});`,
					`\t\t\texpect(observed).toEqual([4, 6]);`,
					`\t\t} finally {`,
					`\t\t\tcleanup();`,
					`\t\t}`,
					`\t\tconst rendered = render(Greeting, { props: { label: 'Hello Bookward' } });`,
					`\t\texpect(rendered.body).toContain('Hello Bookward');`,
					`\t});`,
					`});`,
				].join('\n'),
				'src/lib/browser-helper.ts': `import { CdpBrowserSession } from '#lib/components/svelte-dom-test-harness.js';\nexport const createSession = () => new CdpBrowserSession();\n`,
				'src/lib/browser-reactivity.svelte.spec.ts': [
					`import { flushSync } from 'svelte';`,
					`import { describe, expect, it } from 'vitest';`,
					`import { createSession } from './browser-helper.js';`,
					`describe('chromium-runes project routing and reactivity', () => {`,
					`\tit('executes transitive browser .svelte.spec.ts with client $effect reactivity', () => {`,
					`\t\tconst session = createSession();`,
					`\t\texpect(session.binary).toBe('/stub/chrome');`,
					`\t\tlet count = $state(10);`,
					`\t\tconst log: number[] = [];`,
					`\t\tconst stop = $effect.root(() => {`,
					`\t\t\t$effect(() => { log.push(count); });`,
					`\t\t});`,
					`\t\ttry {`,
					`\t\t\tflushSync();`,
					`\t\t\tflushSync(() => { count = 25; });`,
					`\t\t\texpect(log).toEqual([10, 25]);`,
					`\t\t} finally {`,
					`\t\t\tstop();`,
					`\t\t}`,
					`\t});`,
					`});`,
				].join('\n'),
			});

			try {
				const reportPath = join(workspace, 'vitest-report.json');
				const result = runVitestInWorkspace(
					workspace,
					['--reporter=json', `--outputFile=${reportPath}`],
					tmpdir(),
				);
				expect(
					result.status,
					`stdout:\n${result.stdout}\nstderr:\n${result.stderr}`,
				).toBe(0);
				const report = JSON.parse(readFileSync(reportPath, 'utf8')) as {
					success: boolean;
					numTotalTestSuites: number;
					numPassedTests: number;
					testResults: Array<{ name: string; status: string }>;
				};
				expect(report.success).toBe(true);
				expect(report.numPassedTests).toBe(2);
				expect(
					report.testResults.map((suite) => toPosix(relative(workspace, suite.name))).sort(),
				).toEqual([
					'src/lib/browser-reactivity.svelte.spec.ts',
					'src/lib/counter.svelte.spec.ts',
				]);
			} finally {
				rmSync(workspace, { recursive: true, force: true });
			}
		},
	);

	it(
		'exits with a non-zero code when a runes or browser spec fails instead of silently skipping it',
		{ timeout: 45_000 },
		() => {
			const runesFailWorkspace = createIsolatedVitestWorkspace({
				'src/lib/broken.svelte.spec.ts': [
					`import { flushSync } from 'svelte';`,
					`import { describe, expect, it } from 'vitest';`,
					`describe('failing runes spec', () => {`,
					`\tit('fails the suite with a non-zero exit code', () => {`,
					`\t\tlet value = $state(1);`,
					`\t\tflushSync(() => { value = 2; });`,
					`\t\texpect(value).toBe(999);`,
					`\t});`,
					`});`,
				].join('\n'),
			});
			try {
				const runesFailure = runVitestInWorkspace(runesFailWorkspace);
				expect(runesFailure.status).not.toBe(0);
				expect(`${runesFailure.stdout}\n${runesFailure.stderr}`).toContain(
					'broken.svelte.spec.ts',
				);
			} finally {
				rmSync(runesFailWorkspace, { recursive: true, force: true });
			}

			const chromiumFailWorkspace = createIsolatedVitestWorkspace({
				'src/lib/broken-browser.spec.ts': [
					`import { describe, expect, it } from 'vitest';`,
					`import { resolveChromeBinary } from '#lib/test-chrome.js';`,
					`describe('failing discovered chromium spec', () => {`,
					`\tit('fails the suite with a non-zero exit code', () => {`,
					`\t\texpect(resolveChromeBinary()).toBe('/wrong/chrome');`,
					`\t});`,
					`});`,
				].join('\n'),
			});
			try {
				const chromiumFailure = runVitestInWorkspace(chromiumFailWorkspace);
				expect(chromiumFailure.status).not.toBe(0);
				expect(`${chromiumFailure.stdout}\n${chromiumFailure.stderr}`).toContain(
					'broken-browser.spec.ts',
				);
			} finally {
				rmSync(chromiumFailWorkspace, { recursive: true, force: true });
			}
		},
	);
});
