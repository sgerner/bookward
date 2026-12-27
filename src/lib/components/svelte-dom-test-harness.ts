import type { ChildProcess } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import {
	appendFileSync,
	existsSync,
	mkdirSync,
	readdirSync,
	readFileSync,
	renameSync,
	rmdirSync,
	rmSync,
	writeFileSync,
} from 'node:fs';
import { dirname, isAbsolute, join, posix, relative, resolve } from 'node:path';
import type { Readable, Writable } from 'node:stream';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import tailwindcss from '@tailwindcss/vite';
import { VERSION as SVELTE_COMPILER_VERSION } from 'svelte/compiler';
import ts from 'typescript';
import { build, normalizePath, type Plugin, type PluginOption } from 'vite';
import { resolveChromeBinary, spawnIsolatedChrome } from '../test-chrome.ts';

export { resolveChromeBinary };

export const DEFAULT_TEST_BUNDLE_CACHE_SUBDIR =
	'node_modules/.cache/bookward-vitest-bundles';
export const VITEST_CACHE_MANIFEST_ENV_VAR = 'BOOKWARD_VITEST_CACHE_MANIFEST';

const CACHE_SCHEMA_VERSION = 'v1';
const LUCIDE_BARREL_SPECIFIERS = new Set(['@lucide/svelte', '@lucide/svelte/icons']);

export type LucideResolvedTarget = {
	path: string;
	imported: string;
};

export type LucideExportRegistry = {
	runtimeExports: Map<string, LucideResolvedTarget>;
	typeExports: Set<string>;
};

export type SvelteCompileCacheEvent = {
	id: string;
	kind: 'compile' | 'compile-module';
	cached: boolean;
};

export type TestBuildPluginOptions = {
	rootDir?: string;
	cacheDir?: string;
	dev?: boolean;
	onSvelteCompile?: (event: SvelteCompileCacheEvent) => void;
};

type CachedTransformOutput = {
	code: string;
	map: unknown;
	moduleType?: string;
	meta?: Record<string, unknown>;
};

type CachedBundleRecord = {
	js: string;
	css: string;
	inputs: Array<{ path: string; sha256: string }>;
};

type ToolchainFingerprint = {
	svelte: string;
	vitePluginSvelte: string;
	vite: string;
	tailwindcssVite: string;
	lucideSvelte: string;
	skeleton: string;
};

const toolchainCache = new Map<string, ToolchainFingerprint>();
const lucideRegistryCache = new Map<
	string,
	{ registry: LucideExportRegistry; diskPath: string }
>();
const memoryTransformCache = new Map<string, CachedTransformOutput>();
const memoryBundleCache = new Map<string, CachedBundleRecord>();

export type PruneVitestBundleCacheOptions = {
	rootDir?: string;
	cacheDir?: string;
	manifestPath?: string;
};

export type PruneVitestBundleCacheResult = {
	cacheDir: string;
	manifestPath: string | null;
	pruned: boolean;
	keptFiles: number;
	deletedFiles: number;
	removedDirs: number;
};

function sha256Hex(content: string | Buffer): string {
	return createHash('sha256').update(content).digest('hex');
}

function canonicalizeValue(value: unknown): unknown {
	if (Array.isArray(value)) {
		return value.map((item) => canonicalizeValue(item));
	}
	if (value !== null && typeof value === 'object') {
		const record = value as Record<string, unknown>;
		const sorted: Record<string, unknown> = {};
		for (const key of Object.keys(record).sort()) {
			const entry = record[key];
			if (entry !== undefined) {
				sorted[key] = canonicalizeValue(entry);
			}
		}
		return sorted;
	}
	return value;
}

function canonicalJson(value: unknown): string {
	return JSON.stringify(canonicalizeValue(value));
}

function hasPathSegment(filePath: string, segment: string): boolean {
	return normalizePath(filePath).split('/').includes(segment);
}

function stripModuleQuery(id: string): string {
	const queryIndex = id.indexOf('?');
	return queryIndex === -1 ? id : id.slice(0, queryIndex);
}

function countNewlines(text: string): number {
	let count = 0;
	for (let i = 0; i < text.length; i += 1) {
		if (text.charCodeAt(i) === 10) {
			count += 1;
		}
	}
	return count;
}

function writeCacheFileAtomic(targetPath: string, payload: string): void {
	const dir = dirname(targetPath);
	mkdirSync(dir, { recursive: true });
	const tmpPath = `${targetPath}.${process.pid}.${randomUUID()}.tmp`;
	try {
		writeFileSync(tmpPath, payload, 'utf8');
		renameSync(tmpPath, targetPath);
	} catch {
		try {
			rmSync(tmpPath, { force: true });
		} catch {
			// Best-effort cleanup if atomic persistence failed.
		}
	}
}

function readPackageVersion(rootDir: string, packageName: string): string {
	const pkgJsonPath = join(rootDir, 'node_modules', packageName, 'package.json');
	try {
		const parsed = JSON.parse(readFileSync(pkgJsonPath, 'utf8')) as { version?: unknown };
		return typeof parsed.version === 'string' ? parsed.version : 'unknown';
	} catch {
		return 'unknown';
	}
}

function getToolchainFingerprint(rootDir: string): ToolchainFingerprint {
	const normalizedRoot = normalizePath(rootDir);
	const cached = toolchainCache.get(normalizedRoot);
	if (cached) return cached;
	const fingerprint: ToolchainFingerprint = {
		svelte: SVELTE_COMPILER_VERSION,
		vitePluginSvelte: readPackageVersion(rootDir, '@sveltejs/vite-plugin-svelte'),
		vite: readPackageVersion(rootDir, 'vite'),
		tailwindcssVite: readPackageVersion(rootDir, '@tailwindcss/vite'),
		lucideSvelte: readPackageVersion(rootDir, '@lucide/svelte'),
		skeleton: readPackageVersion(rootDir, '@skeletonlabs/skeleton'),
	};
	toolchainCache.set(normalizedRoot, fingerprint);
	return fingerprint;
}

function isPathInsideDir(targetPath: string, parentDir: string): boolean {
	const rel = relative(parentDir, targetPath);
	return rel !== '' && !rel.startsWith('..') && !isAbsolute(rel);
}

function recordActiveCacheFile(filePath: string, manifestPath?: string): void {
	if (!filePath) return;
	const rawManifest = manifestPath ?? process.env[VITEST_CACHE_MANIFEST_ENV_VAR];
	if (!rawManifest || !rawManifest.trim()) return;
	const resolvedManifest = resolve(rawManifest.trim());
	const resolvedFile = resolve(filePath);
	try {
		mkdirSync(dirname(resolvedManifest), { recursive: true });
		appendFileSync(resolvedManifest, `${resolvedFile}\n`, 'utf8');
	} catch {
		// Best-effort active-set tracking; never fail tests on manifest I/O errors.
	}
}

export function pruneVitestBundleCache(
	options: PruneVitestBundleCacheOptions = {},
): PruneVitestBundleCacheResult {
	const resolvedCacheDir = resolve(
		resolveTestBundleCacheDir(options.rootDir ?? process.cwd(), options.cacheDir),
	);
	const rawManifest = options.manifestPath ?? process.env[VITEST_CACHE_MANIFEST_ENV_VAR];
	if (!rawManifest || !rawManifest.trim()) {
		return {
			cacheDir: resolvedCacheDir,
			manifestPath: null,
			pruned: false,
			keptFiles: 0,
			deletedFiles: 0,
			removedDirs: 0,
		};
	}

	const resolvedManifestPath = resolve(rawManifest.trim());
	let rawManifestText: string;
	try {
		rawManifestText = readFileSync(resolvedManifestPath, 'utf8');
	} catch {
		return {
			cacheDir: resolvedCacheDir,
			manifestPath: resolvedManifestPath,
			pruned: false,
			keptFiles: 0,
			deletedFiles: 0,
			removedDirs: 0,
		};
	}

	const activeFiles = new Set<string>();
	for (const rawLine of rawManifestText.split(/\r?\n/)) {
		const trimmed = rawLine.trim();
		if (!trimmed) continue;
		const candidate = isAbsolute(trimmed)
			? resolve(trimmed)
			: resolve(resolvedCacheDir, trimmed);
		if (isPathInsideDir(candidate, resolvedCacheDir)) {
			activeFiles.add(candidate);
		}
	}

	let keptFiles = 0;
	let deletedFiles = 0;
	let removedDirs = 0;

	const pruneDirectory = (dirPath: string): void => {
		for (const entry of readdirSync(dirPath, { withFileTypes: true })) {
			const entryPath = resolve(dirPath, entry.name);
			if (!isPathInsideDir(entryPath, resolvedCacheDir)) continue;
			if (entryPath === resolvedManifestPath) continue;
			if (entry.isDirectory()) {
				pruneDirectory(entryPath);
				if (readdirSync(entryPath).length === 0) {
					rmdirSync(entryPath);
					removedDirs += 1;
				}
			} else if (activeFiles.has(entryPath)) {
				keptFiles += 1;
			} else {
				rmSync(entryPath, { force: true });
				deletedFiles += 1;
			}
		}
	};

	try {
		if (existsSync(resolvedCacheDir)) {
			pruneDirectory(resolvedCacheDir);
		}
	} finally {
		try {
			rmSync(resolvedManifestPath, { force: true });
		} catch {
			// Best-effort cleanup of the temporary manifest file.
		}
	}

	return {
		cacheDir: resolvedCacheDir,
		manifestPath: resolvedManifestPath,
		pruned: true,
		keptFiles,
		deletedFiles,
		removedDirs,
	};
}

export function resolveTestBundleCacheDir(rootDir = process.cwd(), cacheDir?: string): string {
	return cacheDir ?? join(rootDir, DEFAULT_TEST_BUNDLE_CACHE_SUBDIR);
}

function collectExportedTypeNames(dtsPath: string, targetSet: Set<string>): void {
	if (!existsSync(dtsPath)) return;
	const sourceText = readFileSync(dtsPath, 'utf8');
	const sourceFile = ts.createSourceFile(
		dtsPath,
		sourceText,
		ts.ScriptTarget.Latest,
		false,
		ts.ScriptKind.TS,
	);
	for (const stmt of sourceFile.statements) {
		const isExported =
			ts.canHaveModifiers(stmt) &&
			(ts.getModifiers(stmt)?.some((mod) => mod.kind === ts.SyntaxKind.ExportKeyword) ??
				false);
		if (isExported && (ts.isTypeAliasDeclaration(stmt) || ts.isInterfaceDeclaration(stmt))) {
			targetSet.add(stmt.name.text);
		} else if (
			ts.isExportDeclaration(stmt) &&
			stmt.exportClause &&
			ts.isNamedExports(stmt.exportClause)
		) {
			for (const el of stmt.exportClause.elements) {
				targetSet.add(el.name.text);
			}
		}
	}
}

function resolveLucideWrapperModule(
	wrapperPath: string,
	memo: Map<string, string>,
): string {
	const cached = memo.get(wrapperPath);
	if (cached) return cached;

	if (wrapperPath.endsWith('.js')) {
		const svelteSibling = `${wrapperPath.slice(0, -3)}.svelte`;
		if (existsSync(svelteSibling)) {
			const normalizedSibling = normalizePath(svelteSibling);
			memo.set(wrapperPath, normalizedSibling);
			return normalizedSibling;
		}
	}

	let resolvedPath = normalizePath(wrapperPath);
	if (existsSync(wrapperPath)) {
		const code = readFileSync(wrapperPath, 'utf8');
		const sf = ts.createSourceFile(
			wrapperPath,
			code,
			ts.ScriptTarget.Latest,
			false,
			ts.ScriptKind.JS,
		);
		if (sf.statements.length === 1 && ts.isExportDeclaration(sf.statements[0])) {
			const stmt = sf.statements[0];
			if (
				stmt.moduleSpecifier &&
				ts.isStringLiteral(stmt.moduleSpecifier) &&
				stmt.exportClause &&
				ts.isNamedExports(stmt.exportClause) &&
				stmt.exportClause.elements.length === 1
			) {
				const el = stmt.exportClause.elements[0];
				const imported = (el.propertyName ?? el.name).text;
				if (imported === 'default' && el.name.text === 'default') {
					const candidate = resolve(dirname(wrapperPath), stmt.moduleSpecifier.text);
					if (existsSync(candidate)) {
						resolvedPath = normalizePath(candidate);
					}
				}
			}
		}
	}

	memo.set(wrapperPath, resolvedPath);
	return resolvedPath;
}

export function getLucideExportRegistry(
	rootDir = process.cwd(),
	cacheDir?: string,
): LucideExportRegistry {
	const distDir = join(rootDir, 'node_modules/@lucide/svelte/dist');
	const normalizedDistDir = normalizePath(distDir);
	const resolvedCacheDir = resolveTestBundleCacheDir(rootDir, cacheDir);
	const memoKey = `${normalizedDistDir}\0${normalizePath(resolvedCacheDir)}`;
	const inMemory = lucideRegistryCache.get(memoKey);
	if (inMemory) {
		recordActiveCacheFile(inMemory.diskPath);
		return inMemory.registry;
	}

	const toolchain = getToolchainFingerprint(rootDir);
	const diskKey = sha256Hex(
		canonicalJson({
			schema: CACHE_SCHEMA_VERSION,
			lucideVersion: toolchain.lucideSvelte,
		}),
	);
	const diskPath = join(resolvedCacheDir, `lucide-exports-${diskKey}.json`);

	if (existsSync(diskPath)) {
		try {
			const raw = JSON.parse(readFileSync(diskPath, 'utf8')) as {
				runtimeExports?: unknown;
				typeExports?: unknown;
			};
			if (Array.isArray(raw.runtimeExports) && Array.isArray(raw.typeExports)) {
				const runtimeExports = new Map<string, LucideResolvedTarget>();
				let valid = true;
				for (const item of raw.runtimeExports) {
					if (
						!Array.isArray(item) ||
						item.length !== 2 ||
						typeof item[0] !== 'string' ||
						!item[1] ||
						typeof item[1] !== 'object'
					) {
						valid = false;
						break;
					}
					const meta = item[1] as { relPath?: unknown; imported?: unknown };
					if (typeof meta.relPath !== 'string' || typeof meta.imported !== 'string') {
						valid = false;
						break;
					}
					runtimeExports.set(item[0], {
						path: normalizePath(join(distDir, meta.relPath)),
						imported: meta.imported,
					});
				}
				const typeExports = new Set<string>();
				if (valid) {
					for (const name of raw.typeExports) {
						if (typeof name !== 'string') {
							valid = false;
							break;
						}
						typeExports.add(name);
					}
				}
				if (valid && runtimeExports.size > 0) {
					const hydrated: LucideExportRegistry = { runtimeExports, typeExports };
					recordActiveCacheFile(diskPath);
					lucideRegistryCache.set(memoKey, { registry: hydrated, diskPath });
					return hydrated;
				}
			}
		} catch {
			// Rebuild registry on unreadable or malformed cache file.
		}
	}

	const runtimeExports = new Map<string, LucideResolvedTarget>();
	const typeExports = new Set<string>();
	const wrapperMemo = new Map<string, string>();
	const visited = new Set<string>();

	const walkBarrelModule = (modulePath: string): void => {
		const normalizedModule = normalizePath(modulePath);
		if (visited.has(normalizedModule) || !existsSync(modulePath)) return;
		visited.add(normalizedModule);

		const code = readFileSync(modulePath, 'utf8');
		const sf = ts.createSourceFile(
			modulePath,
			code,
			ts.ScriptTarget.Latest,
			false,
			ts.ScriptKind.JS,
		);
		const moduleDir = dirname(modulePath);

		for (const stmt of sf.statements) {
			if (ts.isExportDeclaration(stmt)) {
				if (!stmt.moduleSpecifier || !ts.isStringLiteral(stmt.moduleSpecifier)) {
					continue;
				}
				const targetAbs = resolve(moduleDir, stmt.moduleSpecifier.text);
				if (!stmt.exportClause) {
					walkBarrelModule(targetAbs);
				} else if (ts.isNamespaceExport(stmt.exportClause)) {
					// Leave namespace barrel exports (e.g. `export * as icons`) on standard resolution.
					continue;
				} else if (ts.isNamedExports(stmt.exportClause)) {
					for (const el of stmt.exportClause.elements) {
						const imported = (el.propertyName ?? el.name).text;
						const exported = el.name.text;
						const finalPath =
							imported === 'default' && targetAbs.endsWith('.js')
								? resolveLucideWrapperModule(targetAbs, wrapperMemo)
								: normalizePath(targetAbs);
						runtimeExports.set(exported, {
							path: finalPath,
							imported,
						});
					}
				}
			} else if (
				ts.isVariableStatement(stmt) &&
				(stmt.modifiers?.some((mod) => mod.kind === ts.SyntaxKind.ExportKeyword) ?? false)
			) {
				for (const decl of stmt.declarationList.declarations) {
					if (ts.isIdentifier(decl.name)) {
						runtimeExports.set(decl.name.text, {
							path: normalizedModule,
							imported: decl.name.text,
						});
					}
				}
			} else if (
				ts.isFunctionDeclaration(stmt) &&
				stmt.name &&
				(stmt.modifiers?.some((mod) => mod.kind === ts.SyntaxKind.ExportKeyword) ?? false)
			) {
				runtimeExports.set(stmt.name.text, {
					path: normalizedModule,
					imported: stmt.name.text,
				});
			}
		}
	};

	walkBarrelModule(join(distDir, 'lucide-svelte.js'));
	collectExportedTypeNames(join(distDir, 'types.d.ts'), typeExports);
	collectExportedTypeNames(join(distDir, 'utils/types.d.ts'), typeExports);

	if (runtimeExports.size > 0) {
		const serializableRuntime = Array.from(runtimeExports.entries()).map(([name, target]) => [
			name,
			{
				relPath: posix.relative(normalizedDistDir, target.path),
				imported: target.imported,
			},
		]);
		writeCacheFileAtomic(
			diskPath,
			JSON.stringify({
				runtimeExports: serializableRuntime,
				typeExports: Array.from(typeExports).sort(),
			}),
		);
		recordActiveCacheFile(diskPath);
	}

	const built: LucideExportRegistry = { runtimeExports, typeExports };
	lucideRegistryCache.set(memoKey, { registry: built, diskPath });
	return built;
}

export function rewriteLucideModuleImports(
	code: string,
	id: string,
	registry: LucideExportRegistry,
): string | null {
	if (!code.includes('@lucide/svelte')) return null;

	const cleanId = stripModuleQuery(id);
	const normalizedCleanId = normalizePath(cleanId);
	if (normalizedCleanId.includes('/node_modules/@lucide/svelte/')) return null;
	if (
		cleanId.endsWith('.css') ||
		cleanId.endsWith('.json') ||
		cleanId.endsWith('.svg') ||
		id.includes('type=style') ||
		id.includes('lang.css')
	) {
		return null;
	}

	const sf = ts.createSourceFile(
		cleanId,
		code,
		ts.ScriptTarget.Latest,
		false,
		ts.ScriptKind.TS,
	);

	const edits: Array<{ start: number; end: number; replacement: string }> = [];

	for (const stmt of sf.statements) {
		if (ts.isImportDeclaration(stmt)) {
			if (
				stmt.attributes ||
				!ts.isStringLiteral(stmt.moduleSpecifier) ||
				!LUCIDE_BARREL_SPECIFIERS.has(stmt.moduleSpecifier.text)
			) {
				continue;
			}
			const clause = stmt.importClause;
			if (!clause || clause.name) {
				continue;
			}
			const start = stmt.getStart(sf);
			const end = stmt.end;
			const trailingNewlines = '\n'.repeat(countNewlines(code.slice(start, end)));

			if (clause.isTypeOnly) {
				edits.push({ start, end, replacement: trailingNewlines });
				continue;
			}
			if (!clause.namedBindings || ts.isNamespaceImport(clause.namedBindings)) {
				continue;
			}
			if (ts.isNamedImports(clause.namedBindings)) {
				const rewrittenStatements: string[] = [];
				const passthroughSpecs: string[] = [];
				let changed = false;

				for (const el of clause.namedBindings.elements) {
					if (el.isTypeOnly) {
						changed = true;
						continue;
					}
					const importedName = (el.propertyName ?? el.name).text;
					const localName = el.name.text;
					const resolved = registry.runtimeExports.get(importedName);
					if (resolved) {
						changed = true;
						if (resolved.imported === 'default') {
							rewrittenStatements.push(
								`import ${localName} from ${JSON.stringify(resolved.path)};`,
							);
						} else if (resolved.imported === localName) {
							rewrittenStatements.push(
								`import { ${localName} } from ${JSON.stringify(resolved.path)};`,
							);
						} else {
							rewrittenStatements.push(
								`import { ${resolved.imported} as ${localName} } from ${JSON.stringify(resolved.path)};`,
							);
						}
					} else if (registry.typeExports.has(importedName)) {
						changed = true;
					} else {
						passthroughSpecs.push(
							importedName === localName ? localName : `${importedName} as ${localName}`,
						);
					}
				}

				if (!changed) continue;
				if (passthroughSpecs.length > 0) {
					rewrittenStatements.push(
						`import { ${passthroughSpecs.join(', ')} } from ${JSON.stringify(stmt.moduleSpecifier.text)};`,
					);
				}
				edits.push({
					start,
					end,
					replacement: `${rewrittenStatements.join(' ')}${trailingNewlines}`,
				});
			}
		} else if (ts.isExportDeclaration(stmt)) {
			if (
				stmt.attributes ||
				!stmt.moduleSpecifier ||
				!ts.isStringLiteral(stmt.moduleSpecifier) ||
				!LUCIDE_BARREL_SPECIFIERS.has(stmt.moduleSpecifier.text)
			) {
				continue;
			}
			const start = stmt.getStart(sf);
			const end = stmt.end;
			const trailingNewlines = '\n'.repeat(countNewlines(code.slice(start, end)));

			if (stmt.isTypeOnly) {
				edits.push({ start, end, replacement: trailingNewlines });
				continue;
			}
			if (!stmt.exportClause || ts.isNamespaceExport(stmt.exportClause)) {
				continue;
			}
			if (ts.isNamedExports(stmt.exportClause)) {
				const rewrittenStatements: string[] = [];
				const passthroughSpecs: string[] = [];
				let changed = false;

				for (const el of stmt.exportClause.elements) {
					if (el.isTypeOnly) {
						changed = true;
						continue;
					}
					const importedName = (el.propertyName ?? el.name).text;
					const exportedName = el.name.text;
					const resolved = registry.runtimeExports.get(importedName);
					if (resolved) {
						changed = true;
						const spec =
							resolved.imported === exportedName
								? exportedName
								: `${resolved.imported} as ${exportedName}`;
						rewrittenStatements.push(
							`export { ${spec} } from ${JSON.stringify(resolved.path)};`,
						);
					} else if (registry.typeExports.has(importedName)) {
						changed = true;
					} else {
						passthroughSpecs.push(
							importedName === exportedName
								? exportedName
								: `${importedName} as ${exportedName}`,
						);
					}
				}

				if (!changed) continue;
				if (passthroughSpecs.length > 0) {
					rewrittenStatements.push(
						`export { ${passthroughSpecs.join(', ')} } from ${JSON.stringify(stmt.moduleSpecifier.text)};`,
					);
				}
				edits.push({
					start,
					end,
					replacement: `${rewrittenStatements.join(' ')}${trailingNewlines}`,
				});
			}
		}
	}

	if (edits.length === 0) return null;

	edits.sort((a, b) => b.start - a.start);
	let rewritten = code;
	for (const edit of edits) {
		rewritten = `${rewritten.slice(0, edit.start)}${edit.replacement}${rewritten.slice(edit.end)}`;
	}
	return rewritten;
}

export function createLucideSubpathPlugin(options: {
	rootDir?: string;
	cacheDir?: string;
} = {}): Plugin {
	const rootDir = options.rootDir ?? process.cwd();
	const resolvedCacheDir = resolveTestBundleCacheDir(rootDir, options.cacheDir);
	let registry: LucideExportRegistry | null = null;

	return {
		name: 'bookward-lucide-direct-subpaths',
		transform(code, id) {
			if (!code.includes('@lucide/svelte')) return null;
			registry ??= getLucideExportRegistry(rootDir, resolvedCacheDir);
			const rewritten = rewriteLucideModuleImports(code, id, registry);
			return rewritten === null ? null : { code: rewritten, map: null };
		},
	};
}

function isValidCachedTransformOutput(candidate: unknown): candidate is CachedTransformOutput {
	if (!candidate || typeof candidate !== 'object') return false;
	const rec = candidate as Record<string, unknown>;
	if (typeof rec.code !== 'string') return false;
	if (rec.moduleType !== undefined && typeof rec.moduleType !== 'string') return false;
	if (rec.meta !== undefined && (rec.meta === null || typeof rec.meta !== 'object')) {
		return false;
	}
	return true;
}

function wrapSveltePluginTransformWithCache(
	plugin: Plugin,
	kind: 'compile' | 'compile-module',
	context: {
		resolvedCacheDir: string;
		toolchain: ToolchainFingerprint;
		dev: boolean;
		onSvelteCompile?: (event: SvelteCompileCacheEvent) => void;
	},
): void {
	const rawTransform = plugin.transform;
	if (!rawTransform || typeof rawTransform !== 'object' || !('handler' in rawTransform)) {
		return;
	}
	const hookObject = rawTransform as {
		handler: (
			this: { environment?: { config?: { consumer?: string; isProduction?: boolean } } },
			code: string,
			id: string,
			hookOptions?: { ssr?: boolean },
		) => Promise<unknown> | unknown;
	};
	const originalHandler = hookObject.handler;
	const normalizedCacheRoot = normalizePath(context.resolvedCacheDir);

	hookObject.handler = async function cachedSvelteTransformHandler(code, id, hookOptions) {
		const ssr =
			this.environment?.config?.consumer === 'server' || Boolean(hookOptions?.ssr);
		const isDev =
			context.dev ||
			(this.environment?.config?.isProduction !== undefined
				? !this.environment.config.isProduction
				: false);
		const runesMode = hasPathSegment(id, 'node_modules') ? 'auto' : 'true';
		const cacheKey = sha256Hex(
			canonicalJson({
				schema: CACHE_SCHEMA_VERSION,
				svelteVersion: context.toolchain.svelte,
				vitePluginSvelteVersion: context.toolchain.vitePluginSvelte,
				kind,
				ssr,
				dev: isDev,
				emitCss: true,
				runesMode,
				id: normalizePath(id),
				codeSha256: sha256Hex(code),
			}),
		);
		const memoryKey = `${normalizedCacheRoot}\0${cacheKey}`;
		const diskPath = join(
			context.resolvedCacheDir,
			'transforms',
			cacheKey.slice(0, 2),
			`${cacheKey}.json`,
		);
		const memoryHit = memoryTransformCache.get(memoryKey);
		if (memoryHit) {
			recordActiveCacheFile(diskPath);
			context.onSvelteCompile?.({ id, kind, cached: true });
			return structuredClone(memoryHit);
		}

		if (existsSync(diskPath)) {
			try {
				const parsed = JSON.parse(readFileSync(diskPath, 'utf8')) as unknown;
				if (isValidCachedTransformOutput(parsed)) {
					recordActiveCacheFile(diskPath);
					memoryTransformCache.set(memoryKey, parsed);
					context.onSvelteCompile?.({ id, kind, cached: true });
					return structuredClone(parsed);
				}
			} catch {
				// Recompile on corrupt or unreadable disk entry.
			}
		}

		const rawResult = await originalHandler.call(this, code, id, hookOptions);
		if (!isValidCachedTransformOutput(rawResult)) {
			return rawResult;
		}

		const serializable: CachedTransformOutput = {
			code: rawResult.code,
			map: rawResult.map ?? null,
			...(rawResult.moduleType !== undefined ? { moduleType: rawResult.moduleType } : {}),
			...(rawResult.meta !== undefined ? { meta: rawResult.meta } : {}),
		};
		memoryTransformCache.set(memoryKey, serializable);
		writeCacheFileAtomic(diskPath, JSON.stringify(serializable));
		recordActiveCacheFile(diskPath);
		context.onSvelteCompile?.({ id, kind, cached: false });
		return structuredClone(serializable);
	};
}

export function createTestBuildPlugins(options: TestBuildPluginOptions = {}): Plugin[] {
	const rootDir = options.rootDir ?? process.cwd();
	const resolvedCacheDir = resolveTestBundleCacheDir(rootDir, options.cacheDir);
	const dev = options.dev ?? false;
	const toolchain = getToolchainFingerprint(rootDir);

	const sveltePlugins = svelte({
		compilerOptions: {
			dev,
			runes: ({ filename }) => (hasPathSegment(filename, 'node_modules') ? undefined : true),
		},
	}) as Plugin[];

	for (const plugin of sveltePlugins) {
		if (plugin.name === 'vite-plugin-svelte:compile') {
			wrapSveltePluginTransformWithCache(plugin, 'compile', {
				resolvedCacheDir,
				toolchain,
				dev,
				onSvelteCompile: options.onSvelteCompile,
			});
		} else if (plugin.name === 'vite-plugin-svelte:compile-module') {
			wrapSveltePluginTransformWithCache(plugin, 'compile-module', {
				resolvedCacheDir,
				toolchain,
				dev,
				onSvelteCompile: options.onSvelteCompile,
			});
		}
	}

	return [
		...sveltePlugins,
		createLucideSubpathPlugin({ rootDir, cacheDir: resolvedCacheDir }),
	];
}

type VirtualFiles = Record<string, string>;

const SVELTEKIT_SHIM_IDS: Record<string, string> = {
	'$app/state': '\0shim:kit-app-state.svelte.js',
	'$app/navigation': '\0shim:kit-app-navigation.svelte.js',
	'$app/forms': '\0shim:kit-app-forms.js',
};

const SVELTEKIT_SHIMS_BY_ID: Record<string, string> = {
	'\0shim:kit-app-state.svelte.js': `
		let _url = $state(new URL('http://bookward.test/'));
		let _shallow = $state(null);
		let _params = $state({});
		let _route = $state({ id: '/' });
		let _status = $state(200);
		let _error = $state(null);
		let _data = $state({});
		let _form = $state(null);
		let _state = $state({});

		export const page = {
			get url() { return _url; },
			set url(next) {
				_url = next instanceof URL ? next : new URL(String(next), 'http://bookward.test/');
				_shallow = null;
			},
			get shallow() { return _shallow; },
			set shallow(next) { _shallow = next; },
			get params() { return _params; },
			set params(next) { _params = next; },
			get route() { return _route; },
			set route(next) { _route = next; },
			get status() { return _status; },
			set status(next) { _status = next; },
			get error() { return _error; },
			set error(next) { _error = next; },
			get data() { return _data; },
			set data(next) { _data = next; },
			get form() { return _form; },
			set form(next) { _form = next; },
			get state() { return _state; },
			set state(next) { _state = next; },
		};
		export const navigating = $state({
			to: null,
			from: null,
			type: null,
			willUnload: false,
			delta: null,
			complete: null,
		});
		export const updated = {
			current: false,
			check: async () => false,
		};
		export function setHarnessPage(patch = {}) {
			if (patch.url instanceof URL) {
				page.url = patch.url;
			} else if (typeof patch.href === 'string') {
				const base = typeof window !== 'undefined' ? window.location.href : page.url.href;
				page.url = new URL(patch.href, base);
			}
			if ('shallow' in patch) {
				page.shallow = patch.shallow;
			}
			if (typeof patch.status === 'number') {
				page.status = patch.status;
			}
			if ('error' in patch) {
				page.error = patch.error;
			}
			if ('data' in patch && patch.data && typeof patch.data === 'object') {
				page.data = patch.data;
			}
			if ('form' in patch) {
				page.form = patch.form;
			}
			if ('state' in patch && patch.state && typeof patch.state === 'object') {
				page.state = patch.state;
			}
		}
		if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
			window.addEventListener('popstate', (event) => {
				const resolved = new URL(window.location.href);
				page.state = event?.state ?? {};
				if (page.shallow !== null) {
					page.shallow = resolved.href === page.url.href ? null : { url: resolved };
				} else {
					page.url = resolved;
				}
			});
		}
	`,
	'\0shim:kit-app-navigation.svelte.js': `
		import { page } from '$app/state';
		export async function refreshAll() {
			if (typeof window !== 'undefined' && typeof window.__mockRefreshAll === 'function') {
				await window.__mockRefreshAll();
			}
		}
		export async function invalidate() {}
		export async function invalidateAll() {
			await refreshAll();
		}
		export function pushState(url, state = {}) {
			const base = typeof window !== 'undefined' ? window.location.href : page.url.href;
			const resolved = new URL(String(url), base);
			if (typeof window !== 'undefined' && window.history) {
				window.history.pushState(state, '', resolved);
			}
			page.state = state;
			page.shallow = { url: resolved };
		}
		export function replaceState(url, state = {}) {
			const base = typeof window !== 'undefined' ? window.location.href : page.url.href;
			const resolved = new URL(String(url), base);
			if (typeof window !== 'undefined' && window.history) {
				window.history.replaceState(state, '', resolved);
			}
			page.state = state;
			page.shallow = { url: resolved };
		}
		export async function goto(url, opts = {}) {
			if (typeof window !== 'undefined' && url !== undefined && url !== null) {
				const resolved = new URL(String(url), window.location.href);
				const state = opts?.state ?? {};
				if (opts?.replaceState || opts?.replace) {
					window.history.replaceState(state, '', resolved);
				} else {
					window.history.pushState(state, '', resolved);
				}
				page.state = state;
				if (opts?.shallow) {
					page.shallow = { url: resolved };
				} else {
					page.url = resolved;
					page.shallow = null;
				}
			}
			if (typeof window !== 'undefined' && typeof window.__mockGoto === 'function') {
				await window.__mockGoto(url, opts);
			} else if (opts?.refreshAll || opts?.invalidateAll) {
				await refreshAll();
			}
		}
		export function beforeNavigate() {}
		export function afterNavigate() {}
		export function onNavigate() {}
		export async function preloadData() {
			return { type: 'loaded', status: 200, data: {} };
		}
		export async function preloadCode() {}
	`,
	'\0shim:kit-app-forms.js': `
		import { page } from '$app/state';
		export async function applyAction(result) {
			if (!result || typeof result !== 'object') return;
			if (result.type === 'success') {
				page.status = typeof result.status === 'number' ? result.status : 200;
				page.form = result.data ?? null;
			} else if (result.type === 'failure') {
				page.status = typeof result.status === 'number' ? result.status : 400;
				page.form = result.data ?? null;
			} else if (result.type === 'error') {
				page.status = typeof result.status === 'number' ? result.status : 500;
				page.error = result.error ?? { message: 'Action failed' };
			} else if (result.type === 'redirect' && result.location && typeof window !== 'undefined') {
				const resolved = new URL(String(result.location), window.location.href);
				window.history.pushState({}, '', resolved);
				page.url = resolved;
				page.shallow = null;
			}
		}
		export function deserialize(text) {
			return JSON.parse(text);
		}
		// Mirrors SvelteKit: an attachment factory, or the deprecated action form.
		export function enhance(formOrSubmit, submit) {
			if (typeof formOrSubmit === 'object') return enhanceForm(formOrSubmit, submit);
			return (form) => enhanceForm(form, formOrSubmit).destroy;
		}
		function enhanceForm(formElement, submit) {
			if (typeof globalThis.__bookwardEnhance === 'function') {
				return globalThis.__bookwardEnhance(formElement, submit);
			}
			if (!formElement || typeof formElement.addEventListener !== 'function') {
				return { destroy() {} };
			}
			const handleSubmit = async (event) => {
				event.preventDefault();
				let cancelled = false;
				const submitter = event.submitter ?? null;
				const action = new URL(
					submitter?.getAttribute?.('formaction') ||
						formElement.getAttribute('action') ||
						window.location.href,
					window.location.href,
				);
				const formData = new FormData(formElement);
				const callback =
					typeof submit === 'function'
						? await submit({
								action,
								formData,
								formElement,
								controller: new AbortController(),
								submitter,
								cancel: () => {
									cancelled = true;
								},
							})
						: undefined;
				if (cancelled) return;
				const mockHandler =
					typeof window !== 'undefined' ? window.__mockFormAction : undefined;
				if (typeof mockHandler === 'function') {
					const outcome = await mockHandler({
						action,
						formData,
						formElement,
						submitter,
					});
					if (!outcome || typeof callback !== 'function') return;
					await callback({
						action,
						formData,
						formElement,
						result: outcome.result,
						update: async (opts) => {
							if (opts?.reset && typeof formElement.reset === 'function') {
								formElement.reset();
							}
							if (typeof outcome.apply === 'function') {
								await outcome.apply(opts);
							}
						},
					});
					return;
				}
				if (typeof window === 'undefined' || !window.__enableNetworkFormActions) {
					return;
				}
				if (submitter && typeof submitter.getAttribute === 'function') {
					const name = submitter.getAttribute('name');
					if (name && !formData.has(name)) {
						formData.append(name, submitter.getAttribute('value') ?? '');
					}
				}
				let result;
				try {
					const response = await fetch(action.toString(), {
						method: 'POST',
						headers: {
							accept: 'application/json',
							'x-sveltekit-action': 'true',
						},
						body: formData,
					});
					const text = await response.text();
					let parsed = null;
					try {
						parsed = text ? deserialize(text) : null;
					} catch {
						parsed = null;
					}
					if (parsed && typeof parsed === 'object' && typeof parsed.type === 'string') {
						result = {
							...parsed,
							status: typeof parsed.status === 'number' ? parsed.status : response.status,
						};
					} else if (response.ok) {
						result = { type: 'success', status: response.status, data: parsed ?? {} };
					} else if (response.status === 413) {
						result = {
							type: 'error',
							status: 413,
							error: parsed && typeof parsed === 'object' ? parsed : { message: text || 'Payload Too Large' },
						};
					} else {
						result = {
							type: 'failure',
							status: response.status,
							data: parsed && typeof parsed === 'object' ? parsed : { message: text || 'Request failed' },
						};
					}
				} catch (err) {
					result = {
						type: 'error',
						status: 500,
						error: { message: err instanceof Error ? err.message : String(err) },
					};
				}
				const runUpdate = async (opts) => {
					if (opts?.reset !== false && typeof formElement.reset === 'function') {
						formElement.reset();
					}
					await applyAction(result);
				};
				if (typeof callback === 'function') {
					await callback({
						action,
						formData,
						formElement,
						result,
						update: runUpdate,
					});
				} else {
					await runUpdate({ reset: true });
				}
			};
			formElement.addEventListener('submit', handleSubmit);
			return {
				destroy() {
					formElement.removeEventListener('submit', handleSubmit);
				},
			};
		}
	`,
};

const NON_DEFAULT_SKELETON_THEME_RE =
	/^@skeletonlabs\/skeleton\/themes\/(?!cerberus(?:$|\?))[a-z0-9-]+$/;

const ROOT_LAYOUT_HOST_VIRTUAL_ID = '\0shim:root-layout-host.svelte';

const HARNESS_SHIMS_HASH = sha256Hex(canonicalJson(SVELTEKIT_SHIMS_BY_ID));

function isValidCachedBundleRecord(candidate: unknown): candidate is CachedBundleRecord {
	if (!candidate || typeof candidate !== 'object') return false;
	const rec = candidate as Record<string, unknown>;
	if (typeof rec.js !== 'string' || typeof rec.css !== 'string') return false;
	if (!Array.isArray(rec.inputs) || rec.inputs.length === 0) return false;
	for (const input of rec.inputs) {
		if (!input || typeof input !== 'object') return false;
		const item = input as Record<string, unknown>;
		if (typeof item.path !== 'string' || typeof item.sha256 !== 'string') return false;
	}
	return true;
}

function tryHashFileSha256(filePath: string): string | null {
	try {
		return sha256Hex(readFileSync(filePath));
	} catch {
		return null;
	}
}

function bundleInputsStillMatch(inputs: ReadonlyArray<{ path: string; sha256: string }>): boolean {
	for (const input of inputs) {
		if (tryHashFileSha256(input.path) !== input.sha256) {
			return false;
		}
	}
	return true;
}

export async function compileSvelteClientBundle(options: {
	entryFile: string;
	files: VirtualFiles;
	includeTailwindAndLayoutCss?: boolean;
	mountWithRootLayout?: boolean;
	layoutData?: Record<string, unknown>;
	plugins?: Plugin[];
	cacheDir?: string;
	onSvelteCompile?: (event: SvelteCompileCacheEvent) => void;
	onBundleCache?: (event: { cached: boolean }) => void;
}): Promise<{ js: string; css: string }> {
	resolveChromeBinary();
	const rootDir = process.cwd();
	const resolvedCacheDir = resolveTestBundleCacheDir(rootDir, options.cacheDir);
	const rootLayoutPath = join(rootDir, 'src/routes/+layout.svelte');
	const layoutCssPath = join(rootDir, 'src/routes/layout.css');
	const themeCalibrationCssPath = join(rootDir, 'src/routes/theme-calibration.css');
	const virtualMap = new Map<string, string>();
	for (const [relPath, code] of Object.entries(options.files)) {
		virtualMap.set(join(rootDir, relPath), code);
	}
	let entryAbsPath = join(rootDir, options.entryFile);
	if (options.mountWithRootLayout && options.entryFile.endsWith('.svelte')) {
		const wrappedEntryAbs = join(rootDir, 'src/routes/__virtual_root_layout_auto_entry.ts');
		virtualMap.set(
			wrappedEntryAbs,
			`
				import { mount } from 'svelte';
				import RootLayoutHost from 'virtual:root-layout-host.svelte';
				import ChildEntry from ${JSON.stringify(entryAbsPath)};
				mount(RootLayoutHost, {
					target: document.getElementById('app')!,
					props: {
						component: ChildEntry,
						layoutData: ${JSON.stringify(options.layoutData ?? {})},
					},
				});
			`,
		);
		entryAbsPath = wrappedEntryAbs;
	}

	const rootLayoutHostCode = `
		<script lang="ts">
			import type { Component } from 'svelte';
			import RootLayout from ${JSON.stringify(rootLayoutPath)};
			let {
				component: Child,
				componentProps = {},
				layoutData = {},
			}: {
				component: Component<Record<string, unknown>>;
				componentProps?: Record<string, unknown>;
				layoutData?: Record<string, unknown>;
			} = $props();
			const mergedLayoutData = $derived({
				user: (componentProps?.data as { user?: unknown } | undefined)?.user ?? null,
				theme: 'cerberus',
				mode: 'system',
				themeColor: '#0f172a',
				themeCss: '',
				...layoutData,
			});
		</script>
		<RootLayout data={mergedLayoutData as never}>
			{#snippet children()}
				<Child {...componentProps} />
			{/snippet}
		</RootLayout>
	`;

	const canCacheAssembledBundle = !options.plugins || options.plugins.length === 0;
	const toolchain = getToolchainFingerprint(rootDir);
	const bundleCacheKey = canCacheAssembledBundle
		? sha256Hex(
				canonicalJson({
					schema: CACHE_SCHEMA_VERSION,
					toolchain,
					shimsHash: HARNESS_SHIMS_HASH,
					rootLayoutHostHash: sha256Hex(rootLayoutHostCode),
					entryFile: options.entryFile,
					files: options.files,
					includeTailwindAndLayoutCss: Boolean(options.includeTailwindAndLayoutCss),
					mountWithRootLayout: Boolean(options.mountWithRootLayout),
					layoutData: options.layoutData ?? null,
				}),
			)
		: '';
	const memoryBundleKey = canCacheAssembledBundle
		? `${normalizePath(resolvedCacheDir)}\0${bundleCacheKey}`
		: '';
	const diskBundlePath = canCacheAssembledBundle
		? join(resolvedCacheDir, 'bundles', bundleCacheKey.slice(0, 2), `${bundleCacheKey}.json`)
		: '';

	if (canCacheAssembledBundle) {
		const memBundle = memoryBundleCache.get(memoryBundleKey);
		if (memBundle && bundleInputsStillMatch(memBundle.inputs)) {
			recordActiveCacheFile(diskBundlePath);
			options.onBundleCache?.({ cached: true });
			return { js: memBundle.js, css: memBundle.css };
		}
		if (existsSync(diskBundlePath)) {
			try {
				const parsed = JSON.parse(readFileSync(diskBundlePath, 'utf8')) as unknown;
				if (isValidCachedBundleRecord(parsed) && bundleInputsStillMatch(parsed.inputs)) {
					recordActiveCacheFile(diskBundlePath);
					memoryBundleCache.set(memoryBundleKey, parsed);
					options.onBundleCache?.({ cached: true });
					return { js: parsed.js, css: parsed.css };
				}
			} catch {
				// Rebuild bundle when cached manifest cannot be parsed.
			}
		}
	}

	const resolvedDiskFiles = new Set<string>();

	const virtualPlugin: Plugin = {
		name: 'bookward-virtual-svelte-dom-harness',
		enforce: 'pre',
		resolveId(source, importer) {
			if (source in SVELTEKIT_SHIM_IDS) {
				return SVELTEKIT_SHIM_IDS[source];
			}
			if (source === 'virtual:root-layout-host.svelte' || source === '$harness/root-layout-host.svelte') {
				return ROOT_LAYOUT_HOST_VIRTUAL_ID;
			}
			if (source === '#lib') {
				const tsIdx = join(rootDir, 'src/lib/index.ts');
				if (existsSync(tsIdx)) return tsIdx;
				return join(rootDir, 'src/lib/index.js');
			}
			if (source.startsWith('#lib/')) {
				const sub = source.slice('#lib/'.length);
				if (sub.endsWith('.svg')) {
					return '\0shim:svg';
				}
				const direct = join(rootDir, 'src/lib', sub);
				if (existsSync(direct)) return direct;
				if (sub.endsWith('.js')) {
					const tsPath = join(rootDir, 'src/lib', `${sub.slice(0, -3)}.ts`);
					if (existsSync(tsPath)) return tsPath;
				}
			}
			if (source.endsWith('.svg')) {
				return '\0shim:svg';
			}
			if (!options.includeTailwindAndLayoutCss) {
				if (
					source === layoutCssPath ||
					(source === './layout.css' && importer === rootLayoutPath)
				) {
					return '\0shim:empty-layout-css.css';
				}
			}
			if (
				source.endsWith('.css?raw') ||
				(NON_DEFAULT_SKELETON_THEME_RE.test(source) && !importer?.endsWith('.css'))
			) {
				return '\0shim:css-raw';
			}
			if (virtualMap.has(source)) {
				return source;
			}
			if (importer && source.startsWith('.')) {
				const importerDir = importer.slice(0, Math.max(0, importer.lastIndexOf('/')));
				const candidate = join(importerDir, source);
				if (virtualMap.has(candidate)) {
					return candidate;
				}
			}
			return null;
		},
		load(id) {
			if (id in SVELTEKIT_SHIMS_BY_ID) {
				return SVELTEKIT_SHIMS_BY_ID[id];
			}
			if (id === ROOT_LAYOUT_HOST_VIRTUAL_ID) {
				return rootLayoutHostCode;
			}
			if (id === '\0shim:svg') {
				return 'export default "data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27/%3E";';
			}
			if (id === '\0shim:empty-layout-css.css') {
				return '';
			}
			if (id === '\0shim:css-raw') {
				return 'export default "";';
			}
			const virtualCode = virtualMap.get(id);
			if (virtualCode !== undefined) {
				return virtualCode;
			}
			return null;
		},
		buildEnd() {
			if (!canCacheAssembledBundle) return;
			for (const moduleId of this.getModuleIds()) {
				if (moduleId.startsWith('\0')) continue;
				const cleanPath = stripModuleQuery(moduleId);
				if (!isAbsolute(cleanPath) || virtualMap.has(cleanPath)) continue;
				resolvedDiskFiles.add(cleanPath);
			}
		},
	};

	const plugins: PluginOption[] = [
		virtualPlugin,
		...(options.includeTailwindAndLayoutCss ? tailwindcss() : []),
		...createTestBuildPlugins({
			rootDir,
			cacheDir: resolvedCacheDir,
			onSvelteCompile: options.onSvelteCompile,
		}),
		...(options.plugins ?? []),
	];

	const result = await build({
		root: rootDir,
		configFile: false,
		logLevel: 'silent',
		plugins,
		resolve: {
			conditions: ['browser', 'import', 'module', 'default'],
		},
		build: {
			write: false,
			minify: false,
			target: 'esnext',
			rolldownOptions: {
				input: entryAbsPath,
				output: {
					format: 'iife',
					name: '__BookwardTestBundle',
				},
			},
		},
	});

	const outputs = Array.isArray(result) ? result : [result];
	let js = '';
	let css = '';
	for (const output of outputs) {
		if (!('output' in output)) continue;
		for (const chunk of output.output) {
			if (chunk.type === 'chunk') {
				js += `${chunk.code}\n`;
			} else if (typeof chunk.fileName === 'string' && chunk.fileName.endsWith('.css')) {
				css += `${String(chunk.source)}\n`;
			}
		}
	}

	if (canCacheAssembledBundle) {
		if (options.includeTailwindAndLayoutCss) {
			resolvedDiskFiles.add(layoutCssPath);
			resolvedDiskFiles.add(themeCalibrationCssPath);
		}
		const inputs: Array<{ path: string; sha256: string }> = [];
		for (const filePath of Array.from(resolvedDiskFiles).sort()) {
			const sha256 = tryHashFileSha256(filePath);
			if (sha256 !== null) {
				inputs.push({ path: filePath, sha256 });
			}
		}
		if (inputs.length > 0) {
			const record: CachedBundleRecord = { js, css, inputs };
			memoryBundleCache.set(memoryBundleKey, record);
			writeCacheFileAtomic(diskBundlePath, JSON.stringify(record));
			recordActiveCacheFile(diskBundlePath);
		}
		options.onBundleCache?.({ cached: false });
	}

	return { js, css };
}

type CdpMessage = {
	id?: number;
	sessionId?: string;
	method?: string;
	params?: Record<string, unknown>;
	result?: Record<string, unknown>;
	error?: { code?: number; message?: string };
};

export type AxSummary = {
	role: string;
	name: string;
	description: string;
	checked?: string;
	pressed?: string;
	selected?: boolean;
	expanded?: boolean;
};

export type PausedFetchRequest = {
	requestId: string;
	url: URL;
	rawUrl: string;
	method: string;
	headers: Record<string, string>;
	postData?: string;
	resourceType?: string;
};

export type PausedFetchResponse = {
	status?: number;
	headers?: Record<string, string | undefined> | Array<{ name: string; value: string }>;
	body?: string | Uint8Array;
	errorReason?:
		| 'Failed'
		| 'Aborted'
		| 'TimedOut'
		| 'AccessDenied'
		| 'ConnectionClosed'
		| 'ConnectionReset'
		| 'ConnectionRefused'
		| 'InternetDisconnected';
};

export type FetchRequestHandler = (
	request: PausedFetchRequest,
) => PausedFetchResponse | null | undefined | Promise<PausedFetchResponse | null | undefined>;

export class CdpBrowserSession {
	private proc: ChildProcess;
	private pipeWrite: Writable;
	private closeProcess: () => Promise<void>;
	private nextId = 1;
	private pending = new Map<
		number,
		{ resolve: (value: Record<string, unknown>) => void; reject: (err: Error) => void }
	>();
	private listeners = new Map<string, Set<(params: Record<string, unknown>) => void>>();
	private sessionId = '';
	private terminalError: Error | null = null;
	private requestHandler: FetchRequestHandler | null = null;

	private constructor(
		proc: ChildProcess,
		pipeWrite: Writable,
		pipeRead: Readable,
		closeProcess: () => Promise<void>,
	) {
		this.proc = proc;
		this.pipeWrite = pipeWrite;
		this.closeProcess = closeProcess;

		pipeWrite.on('error', () => {});
		pipeRead.on('error', () => {});

		let buffer = '';
		pipeRead.setEncoding('utf8');
		pipeRead.on('data', (chunk: string) => {
			buffer += chunk;
			let nullIdx = buffer.indexOf('\0');
			while (nullIdx !== -1) {
				const raw = buffer.slice(0, nullIdx);
				buffer = buffer.slice(nullIdx + 1);
				if (raw.trim()) {
					this.handleMessage(JSON.parse(raw) as CdpMessage);
				}
				nullIdx = buffer.indexOf('\0');
			}
		});

		const rejectPending = (err: Error) => {
			this.terminalError ??= err;
			for (const [, waiter] of this.pending) {
				waiter.reject(this.terminalError);
			}
			this.pending.clear();
		};
		proc.on('error', (err) => {
			rejectPending(new Error(`Chrome process error: ${err.message}`));
		});
		proc.on('exit', () => {
			rejectPending(new Error('Chrome process exited unexpectedly'));
		});
	}

	static async launch(
		viewport = { width: 1280, height: 900 },
		options: { forceReducedMotion?: boolean; onRequest?: FetchRequestHandler } = {},
	): Promise<CdpBrowserSession> {
		const chromeBin = resolveChromeBinary();
		const { proc, close } = spawnIsolatedChrome({
			binary: chromeBin,
			profilePrefix: 'bookward-dom-harness-',
			args: [
				'--headless',
				'--disable-background-networking',
				...(options.forceReducedMotion === false ? [] : ['--force-prefers-reduced-motion']),
				'--remote-debugging-pipe',
				'about:blank',
			],
			stdio: ['ignore', 'ignore', 'pipe', 'pipe', 'pipe'],
		});
		const pipeWrite = proc.stdio[3] as Writable;
		const pipeRead = proc.stdio[4] as Readable;
		const session = new CdpBrowserSession(proc, pipeWrite, pipeRead, close);
		if (options.onRequest) {
			session.setRequestHandler(options.onRequest);
		}
		try {
			await session.init(viewport);
			return session;
		} catch (err) {
			await session.close();
			throw err;
		}
	}

	setRequestHandler(handler: FetchRequestHandler | null) {
		this.requestHandler = handler;
	}

	private handleMessage(msg: CdpMessage) {
		if (typeof msg.id === 'number') {
			const waiter = this.pending.get(msg.id);
			if (!waiter) return;
			this.pending.delete(msg.id);
			if (msg.error) {
				waiter.reject(new Error(msg.error.message ?? 'CDP command failed'));
			} else {
				waiter.resolve(msg.result ?? {});
			}
			return;
		}
		if (msg.method) {
			const handlers = this.listeners.get(msg.method);
			if (handlers) {
				for (const fn of handlers) {
					fn(msg.params ?? {});
				}
			}
		}
	}

	private on(method: string, handler: (params: Record<string, unknown>) => void) {
		if (!this.listeners.has(method)) {
			this.listeners.set(method, new Set());
		}
		this.listeners.get(method)!.add(handler);
	}

	async send(
		method: string,
		params: Record<string, unknown> = {},
		useSession = true,
	): Promise<Record<string, unknown>> {
		if (this.terminalError || this.proc.exitCode !== null || this.proc.signalCode !== null) {
			return Promise.reject(
				this.terminalError ?? new Error('Chrome process exited unexpectedly'),
			);
		}
		const id = this.nextId++;
		const payload: Record<string, unknown> = { id, method, params };
		if (useSession && this.sessionId) {
			payload.sessionId = this.sessionId;
		}
		return new Promise((resolve, reject) => {
			this.pending.set(id, { resolve, reject });
			this.pipeWrite.write(`${JSON.stringify(payload)}\0`, (err) => {
				if (err) {
					const waiter = this.pending.get(id);
					if (waiter) {
						this.pending.delete(id);
						waiter.reject(
							this.terminalError ??
								new Error(`Chrome process exited unexpectedly (${err.message})`),
						);
					}
				}
			});
		});
	}

	private async init(viewport: { width: number; height: number }) {
		const created = await this.send(
			'Target.createTarget',
			{ url: 'about:blank' },
			false,
		);
		const attached = await this.send(
			'Target.attachToTarget',
			{ targetId: created.targetId, flatten: true },
			false,
		);
		this.sessionId = String(attached.sessionId);

		this.on('Fetch.requestPaused', (params) => {
			void (async () => {
				const requestId = String(params.requestId ?? '');
				const request = (params.request ?? {}) as {
					url?: string;
					method?: string;
					headers?: Record<string, string>;
					postData?: string;
				};
				const rawUrl = String(request.url ?? '');
				const method = String(request.method ?? 'GET').toUpperCase();
				const isRootDoc =
					method === 'GET' &&
					(rawUrl === 'http://bookward.test/' || rawUrl === 'http://bookward.test');

				if (this.requestHandler && !isRootDoc) {
					let parsedUrl: URL;
					try {
						parsedUrl = new URL(rawUrl, 'http://bookward.test/');
					} catch {
						parsedUrl = new URL('http://bookward.test/');
					}
					const custom = await this.requestHandler({
						requestId,
						url: parsedUrl,
						rawUrl,
						method,
						headers: request.headers ?? {},
						postData: request.postData,
						resourceType:
							typeof params.resourceType === 'string' ? params.resourceType : undefined,
					});
					if (custom) {
						if (custom.errorReason) {
							await this.send('Fetch.failRequest', {
								requestId,
								errorReason: custom.errorReason,
							}).catch(() => {});
							return;
						}
						const responseHeaders = Array.isArray(custom.headers)
							? [...custom.headers]
							: Object.entries(custom.headers ?? {}).flatMap(([name, value]) =>
									value === undefined ? [] : [{ name, value }],
								);
						if (
							!responseHeaders.some(
								(header) => header.name.toLowerCase() === 'content-type',
							)
						) {
							responseHeaders.push({
								name: 'content-type',
								value: 'application/json; charset=utf-8',
							});
						}
						const bodyBuffer =
							custom.body instanceof Uint8Array
								? Buffer.from(custom.body)
								: Buffer.from(custom.body ?? '', 'utf8');
						await this.send('Fetch.fulfillRequest', {
							requestId,
							responseCode: custom.status ?? 200,
							responseHeaders,
							body: bodyBuffer.toString('base64'),
						}).catch(() => {});
						return;
					}
				}

				const body = isRootDoc
					? '<!doctype html><html lang="en"><head><meta charset="utf-8"><style>.sr-only{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip:rect(0,0,0,0);white-space:nowrap;border-width:0}</style></head><body><div id="app"></div></body></html>'
					: '{}';
				const contentType = isRootDoc
					? 'text/html; charset=utf-8'
					: 'application/json; charset=utf-8';
				await this.send('Fetch.fulfillRequest', {
					requestId,
					responseCode: 200,
					responseHeaders: [{ name: 'content-type', value: contentType }],
					body: Buffer.from(body, 'utf8').toString('base64'),
				}).catch(() => {});
			})();
		});

		await this.send('Fetch.enable', {
			patterns: [{ urlPattern: 'http://bookward.test*' }, { urlPattern: 'https://*' }],
		});
		await this.send('Page.enable');
		await this.send('Runtime.enable');
		await this.send('DOM.enable');
		await this.send('Accessibility.enable');
		await this.setViewport(viewport.width, viewport.height);
	}

	async setViewport(width: number, height: number) {
		await this.send('Emulation.setDeviceMetricsOverride', {
			width,
			height,
			deviceScaleFactor: 1,
			mobile: width < 640,
		});
	}

	async loadBundle(bundle: { js: string; css: string }) {
		await this.send('Page.navigate', { url: 'http://bookward.test/' });
		await this.evaluate(`
			new Promise((resolve) => {
				if (document.readyState === 'complete' || document.readyState === 'interactive') {
					resolve(true);
				} else {
					window.addEventListener('DOMContentLoaded', () => resolve(true), { once: true });
				}
			})
		`);
		if (bundle.css) {
			await this.evaluate(`
				(() => {
					const style = document.createElement('style');
					style.textContent = ${JSON.stringify(bundle.css)};
					document.head.appendChild(style);
				})()
			`);
		}
		await this.evaluate(bundle.js);
	}

	async evaluate<T = unknown>(expression: string): Promise<T> {
		const res = await this.send('Runtime.evaluate', {
			expression,
			awaitPromise: true,
			returnByValue: true,
		});
		if (res.exceptionDetails) {
			const details = res.exceptionDetails as {
				text?: string;
				exception?: { description?: string };
			};
			throw new Error(
				details.exception?.description ?? details.text ?? 'Runtime.evaluate failed',
			);
		}
		const resultObj = (res.result ?? {}) as { value?: T };
		return resultObj.value as T;
	}

	async mouseClickAt(x: number, y: number) {
		await this.send('Input.dispatchMouseEvent', {
			type: 'mousePressed',
			x,
			y,
			button: 'left',
			clickCount: 1,
		});
		await this.send('Input.dispatchMouseEvent', {
			type: 'mouseReleased',
			x,
			y,
			button: 'left',
			clickCount: 1,
		});
	}

	async pressKey(
		key: 'Tab' | 'Enter' | ' ' | 'Escape' | 'ArrowRight' | 'ArrowLeft' | 'Home' | 'End',
		options: { shiftKey?: boolean } = {},
	) {
		const keyMap: Record<
			'Tab' | 'Enter' | ' ' | 'Escape' | 'ArrowRight' | 'ArrowLeft' | 'Home' | 'End',
			{ code: string; vk: number; text?: string }
		> = {
			Tab: { code: 'Tab', vk: 9 },
			Enter: { code: 'Enter', vk: 13, text: '\r' },
			' ': { code: 'Space', vk: 32, text: ' ' },
			Escape: { code: 'Escape', vk: 27 },
			ArrowRight: { code: 'ArrowRight', vk: 39 },
			ArrowLeft: { code: 'ArrowLeft', vk: 37 },
			Home: { code: 'Home', vk: 36 },
			End: { code: 'End', vk: 35 },
		};
		const spec = keyMap[key];
		const modifiers = options.shiftKey ? 8 : 0;
		await this.send('Input.dispatchKeyEvent', {
			type: 'keyDown',
			key,
			code: spec.code,
			windowsVirtualKeyCode: spec.vk,
			nativeVirtualKeyCode: spec.vk,
			modifiers,
			...(spec.text ? { text: spec.text, unmodifiedText: spec.text } : {}),
		});
		await this.send('Input.dispatchKeyEvent', {
			type: 'keyUp',
			key,
			code: spec.code,
			windowsVirtualKeyCode: spec.vk,
			nativeVirtualKeyCode: spec.vk,
			modifiers,
		});
	}

	async captureScreenshot(): Promise<Buffer> {
		const shot = (await this.send('Page.captureScreenshot', { format: 'png' })) as {
			data?: string;
		};
		return Buffer.from(String(shot.data ?? ''), 'base64');
	}

	async getAxSummary(selector: string): Promise<AxSummary> {
		const doc = (await this.send('DOM.getDocument', { depth: 0 })) as {
			root: { nodeId: number };
		};
		const queried = (await this.send('DOM.querySelector', {
			nodeId: doc.root.nodeId,
			selector,
		})) as { nodeId: number };
		if (!queried.nodeId) {
			throw new Error(`Selector not found in DOM: ${selector}`);
		}
		const ax = (await this.send('Accessibility.getPartialAXTree', {
			nodeId: queried.nodeId,
			fetchRelatives: false,
		})) as {
			nodes?: Array<{
				ignored?: boolean;
				role?: { value?: string };
				name?: { value?: string };
				description?: { value?: string };
				properties?: Array<{ name?: string; value?: { value?: unknown } }>;
			}>;
		};
		const target = (ax.nodes ?? []).find((n) => !n.ignored) ?? (ax.nodes ?? [])[0];
		if (!target) {
			throw new Error(`No AX node returned for selector: ${selector}`);
		}
		const checkedProp = target.properties?.find((p) => p.name === 'checked')?.value?.value;
		const pressedProp = target.properties?.find((p) => p.name === 'pressed')?.value?.value;
		const selectedProp = target.properties?.find((p) => p.name === 'selected')?.value?.value;
		const expandedProp = target.properties?.find((p) => p.name === 'expanded')?.value?.value;
		return {
			role: String(target.role?.value ?? ''),
			name: String(target.name?.value ?? ''),
			description: String(target.description?.value ?? ''),
			...(checkedProp !== undefined ? { checked: String(checkedProp) } : {}),
			...(pressedProp !== undefined ? { pressed: String(pressedProp) } : {}),
			...(typeof selectedProp === 'boolean' ? { selected: selectedProp } : {}),
			...(typeof expandedProp === 'boolean' ? { expanded: expandedProp } : {}),
		};
	}

	/** Opens (or switches to) the Details dialog of a book card. */
	async openDetails(id: number): Promise<void> {
		await this.evaluate(`(async () => { ${OPEN_BOOK_DETAILS} await openDetails(${id}); })()`);
	}

	async closeDetails(): Promise<void> {
		await this.evaluate(`document.querySelector('[data-book-details-close]')?.click()`);
	}

	async close() {
		this.terminalError ??= new Error('CDP session closed');
		for (const [, waiter] of this.pending) {
			waiter.reject(this.terminalError);
		}
		this.pending.clear();
		await this.closeProcess();
	}
}

/** Browser-side helper: opens (or switches to) the Details dialog of a book card. */
export const OPEN_BOOK_DETAILS = `
	const openDetails = async (id) => {
		document.querySelector('[data-book-details-close]')?.click();
		for (let i = 0; i < 100; i++) {
			if (document.querySelector('[data-book-details="' + id + '"]')) return;
			document.querySelector(':is([data-book-card="' + id + '"], [data-read-card="' + id + '"]) [data-card-action="details"]')?.click();
			await new Promise((r) => setTimeout(r, 20));
		}
		throw new Error('Details dialog did not open for book ' + id);
	};
`;
