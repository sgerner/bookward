import { spawnSync } from 'node:child_process';
import {
	cpSync,
	existsSync,
	mkdirSync,
	mkdtempSync,
	readdirSync,
	readFileSync,
	rmSync,
	statSync,
	symlinkSync,
	writeFileSync,
} from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, posix, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import ts from 'typescript';
import { describe, expect, it } from 'vitest';
import type { TestProjectInlineConfiguration } from 'vitest/config';
import { buildVitestProjects, CHROMIUM_SPEC_FILES } from '../../vite.config';

const REPO_ROOT = fileURLToPath(new URL('../..', import.meta.url));
const VITEST_CLI_PATH = join(REPO_ROOT, 'node_modules/vitest/vitest.mjs');
const EXACT_SEMVER_RE = /^\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$/;
const MIN_ROOT_DEPENDENCIES = 15;
const SPEC_SUFFIXES = ['.spec.ts', '.spec.js', '.test.ts', '.test.js'] as const;
const BROWSER_HARNESS_TARGETS = new Set([
	join(REPO_ROOT, 'src/lib/test-chrome.ts'),
	join(REPO_ROOT, 'src/lib/components/svelte-dom-test-harness.ts'),
]);
const ALLOWED_FIND_CHROME_BINARY_UNIT_SPECS = new Set([
	'src/lib/actions/modal-focus.spec.ts',
]);
const VITEST_SUITE_AND_TEST_GLOBALS = new Set(['describe', 'it', 'test']);
const VITEST_SKIP_MODIFIERS = new Set(['skip', 'skipIf']);

interface RootPackageJson {
	dependencies?: Record<string, string>;
	devDependencies?: Record<string, string>;
}

interface PackageLockEntry {
	version?: string;
	dependencies?: Record<string, string>;
	devDependencies?: Record<string, string>;
}

interface PackageLockManifest {
	packages?: Record<string, PackageLockEntry>;
}

function validateRootDependencyPins(
	packageJson: RootPackageJson,
	packageLock: PackageLockManifest,
): string[] {
	const errors: string[] = [];
	const dependencies = packageJson.dependencies ?? {};
	const devDependencies = packageJson.devDependencies ?? {};
	const allDeclaredNames = new Set([
		...Object.keys(dependencies),
		...Object.keys(devDependencies),
	]);

	if (allDeclaredNames.size < MIN_ROOT_DEPENDENCIES) {
		errors.push(
			`package.json must declare at least ${MIN_ROOT_DEPENDENCIES} root dependencies, found ${allDeclaredNames.size}`,
		);
	}

	for (const pkgName of Object.keys(dependencies)) {
		if (Object.hasOwn(devDependencies, pkgName)) {
			errors.push(
				`${pkgName} must not be declared in both dependencies and devDependencies`,
			);
		}
	}

	const vitestSpec = devDependencies.vitest;
	if (typeof vitestSpec !== 'string' || vitestSpec.length === 0) {
		errors.push('package.json devDependencies.vitest must be declared');
	}

	for (const section of ['dependencies', 'devDependencies'] as const) {
		const declaredSection = packageJson[section] ?? {};
		for (const [pkgName, versionSpec] of Object.entries(declaredSection)) {
			if (typeof versionSpec !== 'string' || !EXACT_SEMVER_RE.test(versionSpec)) {
				errors.push(
					`${pkgName} must use an exact semver pin, got ${JSON.stringify(versionSpec)}`,
				);
			}
			const lockedDeclared = packageLock.packages?.['']?.[section]?.[pkgName];
			if (lockedDeclared !== versionSpec) {
				errors.push(
					`packages[""].${section}.${pkgName} (${JSON.stringify(lockedDeclared)}) must match package.json ${section}.${pkgName} (${JSON.stringify(versionSpec)})`,
				);
			}
			const resolvedVersion = packageLock.packages?.[`node_modules/${pkgName}`]?.version;
			if (resolvedVersion !== versionSpec) {
				errors.push(
					`packages["node_modules/${pkgName}"].version (${JSON.stringify(resolvedVersion)}) must match package.json ${section}.${pkgName} (${JSON.stringify(versionSpec)})`,
				);
			}
		}
	}

	return errors;
}

function rotatePatchVersion(version: string): string {
	const match = /^(\d+)\.(\d+)\.(\d+)/.exec(version);
	if (!match) {
		throw new Error(`Expected semver version, got ${JSON.stringify(version)}`);
	}
	return `${match[1]}.${match[2]}.${Number(match[3]) + 1}`;
}

function setPinnedDependencyVersion(
	packageJson: RootPackageJson,
	packageLock: PackageLockManifest,
	section: 'dependencies' | 'devDependencies',
	pkgName: string,
	version: string,
): void {
	packageJson[section] = { ...(packageJson[section] ?? {}), [pkgName]: version };
	const packages = packageLock.packages ?? {};
	const rootEntry = packages[''] ?? {};
	packages[''] = {
		...rootEntry,
		[section]: { ...(rootEntry[section] ?? {}), [pkgName]: version },
	};
	packages[`node_modules/${pkgName}`] = {
		...(packages[`node_modules/${pkgName}`] ?? {}),
		version,
	};
	packageLock.packages = packages;
}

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

function matchingProjectNamesForSpec(
	specRelPath: string,
	projects: readonly TestProjectInlineConfiguration[],
): string[] {
	const matched: string[] = [];
	for (const project of projects) {
		const include = project.test?.include ?? [];
		const exclude = project.test?.exclude ?? [];
		const isIncluded = include.some((pattern) => posix.matchesGlob(specRelPath, pattern));
		const isExcluded = exclude.some((pattern) => posix.matchesGlob(specRelPath, pattern));
		if (isIncluded && !isExcluded) {
			const name = project.test?.name;
			matched.push(typeof name === 'string' ? name : (name?.label ?? 'unnamed'));
		}
	}
	return matched;
}

function parseRuntimeModuleSpecifiers(filePath: string): string[] {
	const sourceFile = ts.createSourceFile(
		filePath,
		readFileSync(filePath, 'utf8'),
		ts.ScriptTarget.Latest,
		false,
		ts.ScriptKind.TS,
	);
	const specifiers: string[] = [];
	const visit = (node: ts.Node): void => {
		if (ts.isImportDeclaration(node) && ts.isStringLiteralLike(node.moduleSpecifier)) {
			const clause = node.importClause;
			if (clause?.isTypeOnly) return;
			const onlyTypeNamed =
				!clause?.name &&
				clause?.namedBindings !== undefined &&
				ts.isNamedImports(clause.namedBindings) &&
				clause.namedBindings.elements.length > 0 &&
				clause.namedBindings.elements.every((el) => el.isTypeOnly);
			if (!onlyTypeNamed) {
				specifiers.push(node.moduleSpecifier.text);
			}
			return;
		}
		if (
			ts.isExportDeclaration(node) &&
			!node.isTypeOnly &&
			node.moduleSpecifier &&
			ts.isStringLiteralLike(node.moduleSpecifier)
		) {
			const onlyTypeNamed =
				node.exportClause !== undefined &&
				ts.isNamedExports(node.exportClause) &&
				node.exportClause.elements.length > 0 &&
				node.exportClause.elements.every((el) => el.isTypeOnly);
			if (!onlyTypeNamed) {
				specifiers.push(node.moduleSpecifier.text);
			}
			return;
		}
		if (
			ts.isCallExpression(node) &&
			node.expression.kind === ts.SyntaxKind.ImportKeyword &&
			node.arguments.length >= 1 &&
			ts.isStringLiteralLike(node.arguments[0])
		) {
			specifiers.push(node.arguments[0].text);
		}
		ts.forEachChild(node, visit);
	};
	visit(sourceFile);
	return specifiers;
}

function resolveRepoModule(specifier: string, importerAbsPath: string): string | null {
	const srcDir = join(REPO_ROOT, 'src');
	let basePath: string;
	if (specifier === '#lib') {
		basePath = join(srcDir, 'lib/index');
	} else if (specifier.startsWith('#lib/')) {
		basePath = resolve(srcDir, 'lib', specifier.slice('#lib/'.length));
	} else if (specifier.startsWith('./') || specifier.startsWith('../')) {
		basePath = resolve(dirname(importerAbsPath), specifier);
	} else {
		return null;
	}
	const candidates = [
		basePath,
		...(basePath.endsWith('.js') ? [`${basePath.slice(0, -3)}.ts`] : []),
		`${basePath}.ts`,
		`${basePath}.js`,
		join(basePath, 'index.ts'),
		join(basePath, 'index.js'),
	];
	for (const candidate of candidates) {
		if (
			candidate.startsWith(`${srcDir}${sep}`) &&
			existsSync(candidate) &&
			statSync(candidate).isFile()
		) {
			return candidate;
		}
	}
	return null;
}

function importsBrowserHarness(
	entryAbsPath: string,
	memo = new Map<string, boolean>(),
	visiting = new Set<string>(),
): boolean {
	if (BROWSER_HARNESS_TARGETS.has(entryAbsPath)) return true;
	const cached = memo.get(entryAbsPath);
	if (cached !== undefined) return cached;
	if (visiting.has(entryAbsPath) || entryAbsPath.endsWith('.svelte')) return false;
	visiting.add(entryAbsPath);
	let reachesHarness = false;
	for (const specifier of parseRuntimeModuleSpecifiers(entryAbsPath)) {
		const resolved = resolveRepoModule(specifier, entryAbsPath);
		if (resolved && importsBrowserHarness(resolved, memo, visiting)) {
			reachesHarness = true;
			break;
		}
	}
	visiting.delete(entryAbsPath);
	memo.set(entryAbsPath, reachesHarness);
	return reachesHarness;
}

function findChromiumChromeSkipGuards(
	sourceText: string,
	filePath: string,
	allowFindChromeBinaryUnitTests: boolean,
): string[] {
	const sourceFile = ts.createSourceFile(
		filePath,
		sourceText,
		ts.ScriptTarget.Latest,
		false,
		ts.ScriptKind.TS,
	);
	const violations: string[] = [];

	const isTestCallbackCall = (node: ts.Node): boolean =>
		ts.isCallExpression(node) &&
		ts.isIdentifier(node.expression) &&
		(node.expression.text === 'it' || node.expression.text === 'test');

	const visit = (node: ts.Node, insideTestBody: boolean): void => {
		if (ts.isImportDeclaration(node) && node.importClause?.namedBindings) {
			if (ts.isNamedImports(node.importClause.namedBindings)) {
				for (const element of node.importClause.namedBindings.elements) {
					const importedName = element.propertyName?.text ?? element.name.text;
					if (importedName === 'findChromeBinary' && !allowFindChromeBinaryUnitTests) {
						violations.push('imports findChromeBinary (use resolveChromeBinary instead)');
					}
				}
			}
		}

		if (
			ts.isPropertyAccessExpression(node) &&
			ts.isIdentifier(node.expression) &&
			VITEST_SUITE_AND_TEST_GLOBALS.has(node.expression.text) &&
			VITEST_SKIP_MODIFIERS.has(node.name.text)
		) {
			violations.push(`uses ${node.expression.text}.${node.name.text}`);
		}

		if (
			ts.isCallExpression(node) &&
			ts.isIdentifier(node.expression) &&
			node.expression.text === 'findChromeBinary' &&
			!insideTestBody
		) {
			violations.push('calls findChromeBinary outside a test callback');
		}

		const nextInsideTestBody = insideTestBody || isTestCallbackCall(node);
		ts.forEachChild(node, (child) => visit(child, nextInsideTestBody));
	};

	visit(sourceFile, false);
	return violations;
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
		const packageJson = JSON.parse(
			readFileSync(join(REPO_ROOT, 'package.json'), 'utf8'),
		) as RootPackageJson;
		const packageLock = JSON.parse(
			readFileSync(join(REPO_ROOT, 'package-lock.json'), 'utf8'),
		) as PackageLockManifest;

		expect(validateRootDependencyPins(packageJson, packageLock)).toEqual([]);
	});

	it('accepts rotated exact semver and prerelease pins and rejects ranges, missing vitest, or lockfile mismatches', () => {
		const livePackageJson = JSON.parse(
			readFileSync(join(REPO_ROOT, 'package.json'), 'utf8'),
		) as RootPackageJson;
		const livePackageLock = JSON.parse(
			readFileSync(join(REPO_ROOT, 'package-lock.json'), 'utf8'),
		) as PackageLockManifest;

		const cloneFixture = (): {
			packageJson: RootPackageJson;
			packageLock: PackageLockManifest;
		} => {
			const dependencies = { ...(livePackageJson.dependencies ?? {}) };
			const devDependencies = { ...(livePackageJson.devDependencies ?? {}) };
			const packages: Record<string, PackageLockEntry> = {
				'': {
					dependencies: { ...(livePackageLock.packages?.['']?.dependencies ?? {}) },
					devDependencies: {
						...(livePackageLock.packages?.['']?.devDependencies ?? {}),
					},
				},
			};
			for (const pkgName of [...Object.keys(dependencies), ...Object.keys(devDependencies)]) {
				const key = `node_modules/${pkgName}`;
				const entry = livePackageLock.packages?.[key];
				if (entry) {
					packages[key] = { ...entry };
				}
			}
			return {
				packageJson: { dependencies, devDependencies },
				packageLock: { packages },
			};
		};

		const liveVitest = livePackageJson.devDependencies?.vitest ?? '';
		const liveVite = livePackageJson.devDependencies?.vite ?? '';
		const liveZod = livePackageJson.dependencies?.zod ?? '';

		const rotatedGroup = cloneFixture();
		const rotatedVitest = rotatePatchVersion(liveVitest);
		const rotatedVite = rotatePatchVersion(liveVite);
		const rotatedZod = rotatePatchVersion(liveZod);
		expect(rotatedVitest).not.toBe(liveVitest);
		expect(rotatedVite).not.toBe(liveVite);
		expect(rotatedZod).not.toBe(liveZod);
		setPinnedDependencyVersion(
			rotatedGroup.packageJson,
			rotatedGroup.packageLock,
			'devDependencies',
			'vitest',
			rotatedVitest,
		);
		setPinnedDependencyVersion(
			rotatedGroup.packageJson,
			rotatedGroup.packageLock,
			'devDependencies',
			'vite',
			rotatedVite,
		);
		setPinnedDependencyVersion(
			rotatedGroup.packageJson,
			rotatedGroup.packageLock,
			'dependencies',
			'zod',
			rotatedZod,
		);
		expect(
			validateRootDependencyPins(rotatedGroup.packageJson, rotatedGroup.packageLock),
		).toEqual([]);

		const prereleaseFixture = cloneFixture();
		const prereleaseVitest =
			liveVitest === '5.2.0-beta.1' ? '5.2.0-beta.2' : '5.2.0-beta.1';
		setPinnedDependencyVersion(
			prereleaseFixture.packageJson,
			prereleaseFixture.packageLock,
			'devDependencies',
			'vitest',
			prereleaseVitest,
		);
		expect(
			validateRootDependencyPins(
				prereleaseFixture.packageJson,
				prereleaseFixture.packageLock,
			),
		).toEqual([]);

		const caretFixture = cloneFixture();
		caretFixture.packageJson.devDependencies!.vitest = `^${rotatedVitest}`;
		caretFixture.packageLock.packages![''].devDependencies!.vitest = `^${rotatedVitest}`;
		caretFixture.packageLock.packages!['node_modules/vitest'].version = rotatedVitest;
		expect(
			validateRootDependencyPins(caretFixture.packageJson, caretFixture.packageLock),
		).toEqual([
			`vitest must use an exact semver pin, got "^${rotatedVitest}"`,
			`packages["node_modules/vitest"].version ("${rotatedVitest}") must match package.json devDependencies.vitest ("^${rotatedVitest}")`,
		]);

		const tildeFixture = cloneFixture();
		tildeFixture.packageJson.devDependencies!.vite = `~${rotatedVite}`;
		tildeFixture.packageLock.packages![''].devDependencies!.vite = `~${rotatedVite}`;
		tildeFixture.packageLock.packages!['node_modules/vite'].version = rotatedVite;
		expect(
			validateRootDependencyPins(tildeFixture.packageJson, tildeFixture.packageLock),
		).toEqual([
			`vite must use an exact semver pin, got "~${rotatedVite}"`,
			`packages["node_modules/vite"].version ("${rotatedVite}") must match package.json devDependencies.vite ("~${rotatedVite}")`,
		]);

		const missingVitestBelowFloor = cloneFixture();
		delete missingVitestBelowFloor.packageJson.devDependencies!.vitest;
		expect(
			validateRootDependencyPins(
				missingVitestBelowFloor.packageJson,
				missingVitestBelowFloor.packageLock,
			),
		).toEqual([
			'package.json must declare at least 15 root dependencies, found 14',
			'package.json devDependencies.vitest must be declared',
		]);

		const missingVitestWithFloorMet = cloneFixture();
		delete missingVitestWithFloorMet.packageJson.devDependencies!.vitest;
		setPinnedDependencyVersion(
			missingVitestWithFloorMet.packageJson,
			missingVitestWithFloorMet.packageLock,
			'devDependencies',
			'eslint',
			'9.0.0',
		);
		expect(
			validateRootDependencyPins(
				missingVitestWithFloorMet.packageJson,
				missingVitestWithFloorMet.packageLock,
			),
		).toEqual(['package.json devDependencies.vitest must be declared']);

		const misplacedVitest = cloneFixture();
		delete misplacedVitest.packageJson.devDependencies!.vitest;
		delete misplacedVitest.packageLock.packages![''].devDependencies!.vitest;
		setPinnedDependencyVersion(
			misplacedVitest.packageJson,
			misplacedVitest.packageLock,
			'dependencies',
			'vitest',
			rotatedVitest,
		);
		expect(
			validateRootDependencyPins(misplacedVitest.packageJson, misplacedVitest.packageLock),
		).toEqual(['package.json devDependencies.vitest must be declared']);

		const staleLockfile = cloneFixture();
		staleLockfile.packageJson.devDependencies!.vitest = rotatedVitest;
		expect(
			validateRootDependencyPins(staleLockfile.packageJson, staleLockfile.packageLock),
		).toEqual([
			`packages[""].devDependencies.vitest ("${liveVitest}") must match package.json devDependencies.vitest ("${rotatedVitest}")`,
			`packages["node_modules/vitest"].version ("${liveVitest}") must match package.json devDependencies.vitest ("${rotatedVitest}")`,
		]);

		const staleResolvedVitest = cloneFixture();
		staleResolvedVitest.packageJson.devDependencies!.vitest = rotatedVitest;
		staleResolvedVitest.packageLock.packages![''].devDependencies!.vitest = rotatedVitest;
		expect(
			validateRootDependencyPins(
				staleResolvedVitest.packageJson,
				staleResolvedVitest.packageLock,
			),
		).toEqual([
			`packages["node_modules/vitest"].version ("${liveVitest}") must match package.json devDependencies.vitest ("${rotatedVitest}")`,
		]);

		const staleSiblingNodeModules = cloneFixture();
		staleSiblingNodeModules.packageJson.dependencies!.zod = rotatedZod;
		staleSiblingNodeModules.packageLock.packages![''].dependencies!.zod = rotatedZod;
		expect(
			validateRootDependencyPins(
				staleSiblingNodeModules.packageJson,
				staleSiblingNodeModules.packageLock,
			),
		).toEqual([
			`packages["node_modules/zod"].version ("${liveZod}") must match package.json dependencies.zod ("${rotatedZod}")`,
		]);
	});

	it('routes every repo spec and naming-convention/exception pattern to exactly one project and keeps browser harness specs out of parallel Node projects', () => {
		expect(CHROMIUM_SPEC_FILES).toEqual([...CHROMIUM_SPEC_FILES].sort());
		expect(new Set(CHROMIUM_SPEC_FILES).size).toBe(CHROMIUM_SPEC_FILES.length);
		for (const exceptionPath of CHROMIUM_SPEC_FILES) {
			expect(
				existsSync(join(REPO_ROOT, exceptionPath)),
				`CHROMIUM_SPEC_FILES entry must exist: ${exceptionPath}`,
			).toBe(true);
		}

		const repoSpecFiles = collectRepoSpecFiles(REPO_ROOT);
		expect(repoSpecFiles.length).toBeGreaterThan(50);

		const projects = buildVitestProjects() as TestProjectInlineConfiguration[];
		const harnessMemo = new Map<string, boolean>();

		for (const specRelPath of repoSpecFiles) {
			const matchedProjects = matchingProjectNamesForSpec(specRelPath, projects);
			expect(
				matchedProjects,
				`${specRelPath} must match exactly one Vitest project`,
			).toHaveLength(1);

			if (importsBrowserHarness(join(REPO_ROOT, specRelPath), harnessMemo)) {
				expect(
					['chromium', 'chromium-runes'],
					`${specRelPath} imports the browser harness; name it *.browser.{spec,test}.ts or list it in CHROMIUM_SPEC_FILES`,
				).toContain(matchedProjects[0]);
			}

			if (matchedProjects[0] === 'chromium' || matchedProjects[0] === 'chromium-runes') {
				const specAbsPath = join(REPO_ROOT, specRelPath);
				const skipGuardViolations = findChromiumChromeSkipGuards(
					readFileSync(specAbsPath, 'utf8'),
					specAbsPath,
					ALLOWED_FIND_CHROME_BINARY_UNIT_SPECS.has(specRelPath),
				);
				expect(
					skipGuardViolations,
					`${specRelPath} must fail closed through resolveChromeBinary without silent Chrome skip guards`,
				).toEqual([]);
			}
		}

		expect(
			findChromiumChromeSkipGuards(
				`import { findChromeBinary } from './test-chrome';\nconst skip = findChromeBinary() === null;\ndescribe.skipIf(skip)('suite', () => {});`,
				'synthetic-skip-if.browser.spec.ts',
				false,
			),
		).toEqual([
			'imports findChromeBinary (use resolveChromeBinary instead)',
			'calls findChromeBinary outside a test callback',
			'uses describe.skipIf',
		]);

		expect(
			findChromiumChromeSkipGuards(
				`import { findChromeBinary } from './test-chrome';\ndescribe('suite', () => {\n\tconst chromeIt = findChromeBinary() === null ? it.skip : it;\n\tchromeIt('runs', () => {});\n});`,
				'synthetic-it-skip.browser.spec.ts',
				false,
			),
		).toEqual([
			'imports findChromeBinary (use resolveChromeBinary instead)',
			'calls findChromeBinary outside a test callback',
			'uses it.skip',
		]);

		expect(
			findChromiumChromeSkipGuards(
				`import { findChromeBinary } from '../test-chrome';\ndescribe('unit', () => {\n\tit('checks null', () => { expect(findChromeBinary({ env: { PATH: '' } })).toBeNull(); });\n});`,
				'src/lib/actions/modal-focus.spec.ts',
				true,
			),
		).toEqual([]);

		expect(matchingProjectNamesForSpec('src/lib/vitest-projects.spec.ts', projects)).toEqual([
			'server',
		]);

		const withRunesException = buildVitestProjects([
			...CHROMIUM_SPEC_FILES,
			'src/lib/legacy-dom.svelte.spec.ts',
		]) as TestProjectInlineConfiguration[];

		const conventionSamples: ReadonlyArray<[string, string]> = [
			['src/server.spec.ts', 'server'],
			['src/lib/unit.test.js', 'server'],
			['src/lib/counter.svelte.spec.ts', 'runes'],
			['src/lib/counter.svelte.test.js', 'runes'],
			['src/lib/dialog.browser.spec.ts', 'chromium'],
			['src/lib/dialog.browser.test.js', 'chromium'],
			['src/lib/motion.spec.ts', 'chromium'],
			['src/lib/reactive.browser.svelte.spec.ts', 'chromium-runes'],
			['src/lib/reactive.svelte.browser.spec.ts', 'chromium-runes'],
			['src/lib/legacy-dom.svelte.spec.ts', 'chromium-runes'],
		];
		for (const [samplePath, expectedProject] of conventionSamples) {
			expect(
				matchingProjectNamesForSpec(samplePath, withRunesException),
				`routing for ${samplePath}`,
			).toEqual([expectedProject]);
		}
	});

	it(
		'executes each spec across server, runes, chromium, and chromium-runes exactly once with client $effect reactivity and .svelte SSR',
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
				'src/lib/plain.spec.ts': [
					`import { describe, expect, it } from 'vitest';`,
					`describe('server project', () => {`,
					`\tit('runs standard unit specs once', () => {`,
					`\t\texpect(2 + 2).toBe(4);`,
					`\t});`,
					`});`,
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
				'src/lib/session.browser.spec.ts': [
					`import { describe, expect, it } from 'vitest';`,
					`import { CdpBrowserSession } from '#lib/components/svelte-dom-test-harness.js';`,
					`describe('chromium naming convention', () => {`,
					`\tit('routes *.browser.spec.ts to chromium', () => {`,
					`\t\texpect(new CdpBrowserSession().binary).toBe('/stub/chrome');`,
					`\t});`,
					`});`,
				].join('\n'),
				'src/lib/motion.spec.ts': [
					`import { describe, expect, it } from 'vitest';`,
					`import { resolveChromeBinary } from './test-chrome.js';`,
					`describe('chromium explicit exception', () => {`,
					`\tit('routes CHROMIUM_SPEC_FILES entries once', () => {`,
					`\t\texpect(resolveChromeBinary()).toBe('/stub/chrome');`,
					`\t});`,
					`});`,
				].join('\n'),
				'src/lib/browser-reactivity.browser.svelte.spec.ts': [
					`import { flushSync } from 'svelte';`,
					`import { describe, expect, it } from 'vitest';`,
					`import { CdpBrowserSession } from '#lib/components/svelte-dom-test-harness.js';`,
					`describe('chromium-runes naming convention and reactivity', () => {`,
					`\tit('executes *.browser.svelte.spec.ts with client $effect reactivity', () => {`,
					`\t\texpect(new CdpBrowserSession().binary).toBe('/stub/chrome');`,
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
				expect(report.numPassedTests).toBe(5);
				expect(report.testResults).toHaveLength(5);
				expect(
					report.testResults.map((suite) => toPosix(relative(workspace, suite.name))).sort(),
				).toEqual([
					'src/lib/browser-reactivity.browser.svelte.spec.ts',
					'src/lib/counter.svelte.spec.ts',
					'src/lib/motion.spec.ts',
					'src/lib/plain.spec.ts',
					'src/lib/session.browser.spec.ts',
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
				'src/lib/broken.browser.spec.ts': [
					`import { describe, expect, it } from 'vitest';`,
					`import { resolveChromeBinary } from '#lib/test-chrome.js';`,
					`describe('failing browser convention spec', () => {`,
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
					'broken.browser.spec.ts',
				);
			} finally {
				rmSync(chromiumFailWorkspace, { recursive: true, force: true });
			}
		},
	);
});
