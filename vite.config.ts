import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative, resolve, sep } from 'node:path';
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

const SPEC_FILE_SUFFIXES = ['.spec.ts', '.spec.js', '.test.ts', '.test.js'] as const;
const SVELTE_RUNES_SPEC_SUFFIXES = [
	'.svelte.spec.ts',
	'.svelte.spec.js',
	'.svelte.test.ts',
	'.svelte.test.js',
] as const;
const BROWSER_HARNESS_REL_PATHS = [
	'src/lib/test-chrome.ts',
	'src/lib/test-chrome.js',
	'src/lib/components/svelte-dom-test-harness.ts',
	'src/lib/components/svelte-dom-test-harness.js',
] as const;
const MODULE_EXTENSION_CANDIDATES = ['.ts', '.js', '.mts', '.mjs'] as const;
const INDEX_FILE_CANDIDATES = ['index.ts', 'index.js', 'index.mts', 'index.mjs'] as const;
const REGEX_PREFIX_KEYWORDS = new Set([
	'await',
	'case',
	'delete',
	'do',
	'else',
	'in',
	'instanceof',
	'new',
	'of',
	'return',
	'throw',
	'typeof',
	'void',
	'yield',
]);

type LexToken = {
	kind: 'ident' | 'privateIdent' | 'string' | 'number' | 'regex' | 'punct';
	value: string;
};

export function isSvelteRunesSpecFile(relPath: string): boolean {
	return SVELTE_RUNES_SPEC_SUFFIXES.some((suffix) => relPath.endsWith(suffix));
}

function isTestSpecFile(relPath: string): boolean {
	return SPEC_FILE_SUFFIXES.some((suffix) => relPath.endsWith(suffix));
}

function toPosixPath(filePath: string): string {
	return sep === '/' ? filePath : filePath.split(sep).join('/');
}

function isIdentStart(code: number): boolean {
	return (
		(code >= 65 && code <= 90) ||
		(code >= 97 && code <= 122) ||
		code === 95 ||
		code === 36 ||
		code >= 128
	);
}

function isIdentPart(code: number): boolean {
	return isIdentStart(code) || (code >= 48 && code <= 57);
}

function isAsciiDigit(code: number): boolean {
	return code >= 48 && code <= 57;
}

const CONTROL_PAREN_KEYWORDS = new Set(['if', 'while', 'for', 'with']);

function canStartRegex(prev: LexToken | undefined): boolean {
	if (!prev) return true;
	if (prev.kind === 'punct') {
		return (
			prev.value !== ')' &&
			prev.value !== ']' &&
			prev.value !== '++' &&
			prev.value !== '--' &&
			prev.value !== '`' &&
			prev.value !== '!_post'
		);
	}
	if (prev.kind === 'ident') {
		return REGEX_PREFIX_KEYWORDS.has(prev.value);
	}
	return false;
}

function scanTemplateSegment(
	source: string,
	startIndex: number,
): { kind: 'closed'; nextIndex: number; value: string } | { kind: 'expr'; nextIndex: number } {
	let value = '';
	let j = startIndex;
	const len = source.length;
	while (j < len) {
		const ch = source[j];
		if (ch === '\\') {
			if (j + 1 < len) {
				value += source[j + 1];
				j += 2;
			} else {
				j += 1;
			}
			continue;
		}
		if (ch === '`') {
			return { kind: 'closed', nextIndex: j + 1, value };
		}
		if (ch === '$' && source[j + 1] === '{') {
			return { kind: 'expr', nextIndex: j + 2 };
		}
		value += ch;
		j += 1;
	}
	return { kind: 'closed', nextIndex: len, value };
}

function extractSvelteScripts(source: string): string {
	const lower = source.toLowerCase();
	const chunks: string[] = [];
	let pos = 0;
	while (pos < source.length) {
		const openTag = lower.indexOf('<script', pos);
		if (openTag === -1) break;
		const afterName = lower.charCodeAt(openTag + 7);
		if (
			afterName !== 62 && // >
			afterName !== 47 && // /
			!(afterName <= 32)
		) {
			pos = openTag + 7;
			continue;
		}
		let cursor = openTag + 7;
		let quote: string | null = null;
		while (cursor < source.length) {
			const ch = source[cursor];
			if (quote) {
				if (ch === quote) quote = null;
				cursor += 1;
				continue;
			}
			if (ch === '"' || ch === "'") {
				quote = ch;
				cursor += 1;
				continue;
			}
			if (ch === '>') break;
			cursor += 1;
		}
		if (cursor >= source.length) break;
		if (source[cursor - 1] === '/') {
			pos = cursor + 1;
			continue;
		}
		const bodyStart = cursor + 1;
		const closeTag = lower.indexOf('</script', bodyStart);
		if (closeTag === -1) {
			chunks.push(source.slice(bodyStart));
			break;
		}
		chunks.push(source.slice(bodyStart, closeTag));
		const closeEnd = lower.indexOf('>', closeTag + 8);
		pos = closeEnd === -1 ? source.length : closeEnd + 1;
	}
	return chunks.join('\n');
}

function tokenizeModuleSource(source: string): LexToken[] {
	const tokens: LexToken[] = [];
	const templateBraceDepths: number[] = [];
	const parenIsControlCondition: boolean[] = [];
	const len = source.length;
	let i = 0;
	let failedRegexLineEnd = -1;

	if (source.startsWith('#!')) {
		const nl = source.indexOf('\n');
		i = nl === -1 ? len : nl + 1;
	}

	while (i < len) {
		const code = source.charCodeAt(i);
		if (code <= 32 || code === 0xfeff) {
			i += 1;
			continue;
		}

		const ch = source[i];
		const next = source[i + 1];

		if (ch === '/' && next === '/') {
			i += 2;
			while (i < len && source[i] !== '\n' && source[i] !== '\r') {
				i += 1;
			}
			continue;
		}

		if (ch === '/' && next === '*') {
			const closeIdx = source.indexOf('*/', i + 2);
			i = closeIdx === -1 ? len : closeIdx + 2;
			continue;
		}

		if (ch === "'" || ch === '"') {
			const quote = ch;
			let value = '';
			i += 1;
			while (i < len) {
				const c = source[i];
				if (c === '\\') {
					if (i + 1 < len) {
						value += source[i + 1];
						i += 2;
					} else {
						i += 1;
					}
					continue;
				}
				if (c === quote) {
					i += 1;
					break;
				}
				if (c === '\n' || c === '\r') {
					break;
				}
				value += c;
				i += 1;
			}
			tokens.push({ kind: 'string', value });
			continue;
		}

		if (ch === '`') {
			const segment = scanTemplateSegment(source, i + 1);
			if (segment.kind === 'closed') {
				tokens.push({ kind: 'string', value: segment.value });
			} else {
				templateBraceDepths.push(0);
				tokens.push({ kind: 'punct', value: '${' });
			}
			i = segment.nextIndex;
			continue;
		}

		if (ch === '{') {
			if (templateBraceDepths.length > 0) {
				templateBraceDepths[templateBraceDepths.length - 1] += 1;
			}
			tokens.push({ kind: 'punct', value: '{' });
			i += 1;
			continue;
		}

		if (ch === '}') {
			if (
				templateBraceDepths.length > 0 &&
				templateBraceDepths[templateBraceDepths.length - 1] === 0
			) {
				templateBraceDepths.pop();
				tokens.push({ kind: 'punct', value: '}' });
				const tail = scanTemplateSegment(source, i + 1);
				if (tail.kind === 'closed') {
					tokens.push({ kind: 'punct', value: '`' });
				} else {
					templateBraceDepths.push(0);
					tokens.push({ kind: 'punct', value: '${' });
				}
				i = tail.nextIndex;
				continue;
			}
			if (templateBraceDepths.length > 0) {
				templateBraceDepths[templateBraceDepths.length - 1] -= 1;
			}
			tokens.push({ kind: 'punct', value: '}' });
			i += 1;
			continue;
		}

		if (ch === '/' && i > failedRegexLineEnd && canStartRegex(tokens[tokens.length - 1])) {
			let j = i + 1;
			let inCharClass = false;
			let closedAt = -1;
			while (j < len) {
				const rc = source[j];
				if (rc === '\n' || rc === '\r') break;
				if (rc === '\\') {
					if (j + 1 < len && source[j + 1] !== '\n' && source[j + 1] !== '\r') {
						j += 2;
						continue;
					}
					break;
				}
				if (rc === '[') {
					inCharClass = true;
					j += 1;
					continue;
				}
				if (rc === ']') {
					inCharClass = false;
					j += 1;
					continue;
				}
				if (rc === '/' && !inCharClass) {
					closedAt = j;
					break;
				}
				j += 1;
			}
			if (closedAt !== -1) {
				let end = closedAt + 1;
				while (end < len && isIdentPart(source.charCodeAt(end))) {
					end += 1;
				}
				tokens.push({ kind: 'regex', value: '' });
				i = end;
				continue;
			}
			failedRegexLineEnd = j;
			tokens.push({ kind: 'punct', value: '/' });
			i += 1;
			continue;
		}

		if (ch === '#' && i + 1 < len && isIdentStart(source.charCodeAt(i + 1))) {
			const start = i;
			i += 2;
			while (i < len && isIdentPart(source.charCodeAt(i))) {
				i += 1;
			}
			tokens.push({ kind: 'privateIdent', value: source.slice(start, i) });
			continue;
		}

		if (isIdentStart(code)) {
			const start = i;
			i += 1;
			while (i < len && isIdentPart(source.charCodeAt(i))) {
				i += 1;
			}
			tokens.push({ kind: 'ident', value: source.slice(start, i) });
			continue;
		}

		if (isAsciiDigit(code)) {
			i += 1;
			while (i < len) {
				const nc = source.charCodeAt(i);
				if (isIdentPart(nc) || nc === 46) {
					i += 1;
				} else {
					break;
				}
			}
			tokens.push({ kind: 'number', value: '' });
			continue;
		}

		if (ch === '+' && next === '+') {
			tokens.push({ kind: 'punct', value: '++' });
			i += 2;
			continue;
		}
		if (ch === '-' && next === '-') {
			tokens.push({ kind: 'punct', value: '--' });
			i += 2;
			continue;
		}
		if (ch === '=' && next === '>') {
			tokens.push({ kind: 'punct', value: '=>' });
			i += 2;
			continue;
		}
		if (ch === '.' && next === '.' && source[i + 2] === '.') {
			tokens.push({ kind: 'punct', value: '...' });
			i += 3;
			continue;
		}

		if (ch === '(') {
			const prev = tokens[tokens.length - 1];
			parenIsControlCondition.push(
				Boolean(prev?.kind === 'ident' && CONTROL_PAREN_KEYWORDS.has(prev.value)),
			);
			tokens.push({ kind: 'punct', value: '(' });
			i += 1;
			continue;
		}
		if (ch === ')') {
			const isControl = parenIsControlCondition.pop() ?? false;
			tokens.push({ kind: 'punct', value: isControl ? ')_ctrl' : ')' });
			i += 1;
			continue;
		}
		if (ch === '!' && next !== '=') {
			const isPrefix = canStartRegex(tokens[tokens.length - 1]);
			tokens.push({ kind: 'punct', value: isPrefix ? '!' : '!_post' });
			i += 1;
			continue;
		}

		tokens.push({ kind: 'punct', value: ch });
		i += 1;
	}

	return tokens;
}

function parseNamedSpecifierList(
	tokens: readonly LexToken[],
	openBraceIndex: number,
): { closeBraceIndex: number; hasRuntime: boolean } | null {
	let idx = openBraceIndex + 1;
	let hasRuntime = false;
	let itemTokens: LexToken[] = [];

	const flushItem = () => {
		if (itemTokens.length === 0) return;
		const isTypeOnly =
			itemTokens.length >= 2 &&
			itemTokens[0].kind === 'ident' &&
			itemTokens[0].value === 'type' &&
			!(itemTokens.length === 3 && itemTokens[1].kind === 'ident' && itemTokens[1].value === 'as');
		if (!isTypeOnly) {
			hasRuntime = true;
		}
		itemTokens = [];
	};

	while (idx < tokens.length) {
		const tok = tokens[idx];
		if (tok.kind === 'punct' && tok.value === '}') {
			flushItem();
			return { closeBraceIndex: idx, hasRuntime };
		}
		if (tok.kind === 'punct' && tok.value === ',') {
			flushItem();
			idx += 1;
			continue;
		}
		itemTokens.push(tok);
		idx += 1;
	}

	return null;
}

function findMatchingCloseParen(tokens: readonly LexToken[], openParenIndex: number): number {
	let depth = 0;
	for (let idx = openParenIndex; idx < tokens.length; idx += 1) {
		const tok = tokens[idx];
		if (tok.kind !== 'punct') continue;
		if (tok.value === '(') depth += 1;
		else if (tok.value === ')' || tok.value === ')_ctrl') {
			depth -= 1;
			if (depth === 0) return idx;
		}
	}
	return -1;
}

function scanRuntimeImportSpecifiers(source: string): string[] {
	const tokens = tokenizeModuleSource(source);
	const specifiers: string[] = [];
	let idx = 0;

	while (idx < tokens.length) {
		const tok = tokens[idx];
		const prev = tokens[idx - 1];

		if (tok.kind === 'ident' && tok.value === 'import') {
			if (
				(prev?.kind === 'punct' && prev.value === '.') ||
				(prev?.kind === 'ident' && prev.value === 'typeof')
			) {
				idx += 1;
				continue;
			}

			const next = tokens[idx + 1];
			if (next?.kind === 'punct' && next.value === '(') {
				const arg = tokens[idx + 2];
				const afterArg = tokens[idx + 3];
				if (
					arg?.kind === 'string' &&
					afterArg?.kind === 'punct' &&
					(afterArg.value === ')' || afterArg.value === ',')
				) {
					const closeParen =
						afterArg.value === ')' ? idx + 3 : findMatchingCloseParen(tokens, idx + 1);
					const afterCall = closeParen === -1 ? undefined : tokens[closeParen + 1];
					const member = closeParen === -1 ? undefined : tokens[closeParen + 2];
					const isTsImportType =
						afterCall?.kind === 'punct' &&
						afterCall.value === '.' &&
						member?.kind === 'ident' &&
						member.value !== 'then' &&
						member.value !== 'catch' &&
						member.value !== 'finally';
					if (!isTsImportType) {
						specifiers.push(arg.value);
					}
				}
				idx += 1;
				continue;
			}

			if (next?.kind === 'string') {
				specifiers.push(next.value);
				idx += 2;
				continue;
			}

			if (next?.kind === 'ident' && next.value === 'type') {
				const t2 = tokens[idx + 2];
				const t3 = tokens[idx + 3];
				const isTypeModifier =
					(t2?.kind === 'punct' && (t2.value === '{' || t2.value === '*')) ||
					(t2?.kind === 'ident' && !(t2.value === 'from' && t3?.kind === 'string'));
				if (isTypeModifier) {
					let cursor = idx + 2;
					if (t2?.kind === 'punct' && t2.value === '{') {
						const named = parseNamedSpecifierList(tokens, cursor);
						cursor = named ? named.closeBraceIndex + 1 : cursor + 1;
					} else if (
						t2?.kind === 'punct' &&
						t2.value === '*' &&
						tokens[cursor + 1]?.kind === 'ident' &&
						tokens[cursor + 1].value === 'as' &&
						tokens[cursor + 2]?.kind === 'ident'
					) {
						cursor += 3;
					} else {
						cursor += 1;
					}
					if (
						tokens[cursor]?.kind === 'ident' &&
						tokens[cursor].value === 'from' &&
						tokens[cursor + 1]?.kind === 'string'
					) {
						idx = cursor + 2;
					} else {
						idx = cursor;
					}
					continue;
				}
			}

			let cursor = idx + 1;
			let hasRuntimeBinding = false;
			if (tokens[cursor]?.kind === 'ident') {
				hasRuntimeBinding = true;
				cursor += 1;
				if (tokens[cursor]?.kind === 'punct' && tokens[cursor].value === ',') {
					cursor += 1;
				}
			}
			if (tokens[cursor]?.kind === 'punct' && tokens[cursor].value === '*') {
				if (
					tokens[cursor + 1]?.kind === 'ident' &&
					tokens[cursor + 1].value === 'as' &&
					tokens[cursor + 2]?.kind === 'ident'
				) {
					hasRuntimeBinding = true;
					cursor += 3;
				}
			} else if (tokens[cursor]?.kind === 'punct' && tokens[cursor].value === '{') {
				const named = parseNamedSpecifierList(tokens, cursor);
				if (!named) {
					idx += 1;
					continue;
				}
				if (named.hasRuntime) {
					hasRuntimeBinding = true;
				}
				cursor = named.closeBraceIndex + 1;
			}

			if (
				tokens[cursor]?.kind === 'ident' &&
				tokens[cursor].value === 'from' &&
				tokens[cursor + 1]?.kind === 'string'
			) {
				if (hasRuntimeBinding) {
					specifiers.push(tokens[cursor + 1].value);
				}
				idx = cursor + 2;
				continue;
			}
		} else if (tok.kind === 'ident' && tok.value === 'export') {
			if (prev?.kind === 'punct' && prev.value === '.') {
				idx += 1;
				continue;
			}
			const next = tokens[idx + 1];
			if (
				next?.kind === 'ident' &&
				next.value === 'type' &&
				tokens[idx + 2]?.kind === 'punct' &&
				(tokens[idx + 2].value === '{' || tokens[idx + 2].value === '*')
			) {
				let cursor = idx + 2;
				if (tokens[cursor].value === '{') {
					const named = parseNamedSpecifierList(tokens, cursor);
					cursor = named ? named.closeBraceIndex + 1 : cursor + 1;
				} else {
					cursor += 1;
					if (
						tokens[cursor]?.kind === 'ident' &&
						tokens[cursor].value === 'as' &&
						(tokens[cursor + 1]?.kind === 'ident' || tokens[cursor + 1]?.kind === 'string')
					) {
						cursor += 2;
					}
				}
				if (
					tokens[cursor]?.kind === 'ident' &&
					tokens[cursor].value === 'from' &&
					tokens[cursor + 1]?.kind === 'string'
				) {
					idx = cursor + 2;
				} else {
					idx = cursor;
				}
				continue;
			}

			if (next?.kind === 'punct' && next.value === '*') {
				let cursor = idx + 2;
				if (
					tokens[cursor]?.kind === 'ident' &&
					tokens[cursor].value === 'as' &&
					(tokens[cursor + 1]?.kind === 'ident' || tokens[cursor + 1]?.kind === 'string')
				) {
					cursor += 2;
				}
				if (
					tokens[cursor]?.kind === 'ident' &&
					tokens[cursor].value === 'from' &&
					tokens[cursor + 1]?.kind === 'string'
				) {
					specifiers.push(tokens[cursor + 1].value);
					idx = cursor + 2;
					continue;
				}
			} else if (next?.kind === 'punct' && next.value === '{') {
				const named = parseNamedSpecifierList(tokens, idx + 1);
				if (named) {
					const cursor = named.closeBraceIndex + 1;
					if (
						tokens[cursor]?.kind === 'ident' &&
						tokens[cursor].value === 'from' &&
						tokens[cursor + 1]?.kind === 'string'
					) {
						if (named.hasRuntime) {
							specifiers.push(tokens[cursor + 1].value);
						}
						idx = cursor + 2;
						continue;
					}
				}
			}
		}

		idx += 1;
	}

	return specifiers;
}

function collectSpecFilesUnderSrc(srcDir: string): string[] {
	if (!existsSync(srcDir)) return [];
	const discovered: string[] = [];
	const stack = [srcDir];
	while (stack.length > 0) {
		const currentDir = stack.pop()!;
		let entries;
		try {
			entries = readdirSync(currentDir, { withFileTypes: true });
		} catch {
			continue;
		}
		for (const entry of entries) {
			const absPath = join(currentDir, entry.name);
			if (entry.isDirectory()) {
				stack.push(absPath);
			} else if (entry.isFile() && isTestSpecFile(entry.name)) {
				discovered.push(absPath);
			}
		}
	}
	return discovered;
}

function resolveLocalModulePath(
	specifier: string,
	importerAbsPath: string,
	srcDir: string,
	isRegularFile: (filePath: string) => boolean,
): string | null {
	let basePath: string;
	if (specifier === '#lib') {
		basePath = join(srcDir, 'lib', 'index');
	} else if (specifier.startsWith('#lib/')) {
		basePath = resolve(srcDir, 'lib', specifier.slice('#lib/'.length));
	} else if (
		specifier === '.' ||
		specifier === '..' ||
		specifier.startsWith('./') ||
		specifier.startsWith('../')
	) {
		basePath = resolve(dirname(importerAbsPath), specifier);
	} else {
		return null;
	}

	const isWithinSrc = (candidate: string): boolean =>
		candidate === srcDir || candidate.startsWith(`${srcDir}${sep}`);

	if (!isWithinSrc(basePath)) return null;

	if (isRegularFile(basePath)) return basePath;

	if (basePath.endsWith('.js')) {
		const tsCandidate = `${basePath.slice(0, -3)}.ts`;
		if (isRegularFile(tsCandidate)) return tsCandidate;
	} else if (basePath.endsWith('.mjs')) {
		const mtsCandidate = `${basePath.slice(0, -4)}.mts`;
		if (isRegularFile(mtsCandidate)) return mtsCandidate;
	} else if (basePath.endsWith('.cjs')) {
		const ctsCandidate = `${basePath.slice(0, -4)}.cts`;
		if (isRegularFile(ctsCandidate)) return ctsCandidate;
	}

	for (const ext of MODULE_EXTENSION_CANDIDATES) {
		const candidate = `${basePath}${ext}`;
		if (isRegularFile(candidate)) return candidate;
	}

	for (const indexFile of INDEX_FILE_CANDIDATES) {
		const candidate = join(basePath, indexFile);
		if (isWithinSrc(candidate) && isRegularFile(candidate)) return candidate;
	}

	return null;
}

export function discoverChromiumSpecFiles(rootDir: string = CONFIG_DIR): string[] {
	const resolvedRoot = resolve(rootDir);
	const srcDir = join(resolvedRoot, 'src');
	const specAbsPaths = collectSpecFilesUnderSrc(srcDir);
	if (specAbsPaths.length === 0) return [];

	const regularFileCache = new Map<string, boolean>();
	const isRegularFile = (filePath: string): boolean => {
		const cached = regularFileCache.get(filePath);
		if (cached !== undefined) return cached;
		let ok = false;
		try {
			ok = existsSync(filePath) && statSync(filePath).isFile();
		} catch {
			ok = false;
		}
		regularFileCache.set(filePath, ok);
		return ok;
	};

	const harnessTargets = BROWSER_HARNESS_REL_PATHS.map((rel) => join(resolvedRoot, rel)).filter(
		isRegularFile,
	);
	if (harnessTargets.length === 0) return [];

	const visitedForward = new Set<string>(specAbsPaths);
	const forwardQueue = [...specAbsPaths];
	let forwardHead = 0;
	const importersOf = new Map<string, Set<string>>();

	while (forwardHead < forwardQueue.length) {
		const currentFile = forwardQueue[forwardHead];
		forwardHead += 1;
		let rawSource: string;
		try {
			rawSource = readFileSync(currentFile, 'utf8');
		} catch {
			continue;
		}
		const scanTarget = currentFile.endsWith('.svelte')
			? extractSvelteScripts(rawSource)
			: rawSource;
		const specifiers = scanRuntimeImportSpecifiers(scanTarget);
		for (const specifier of specifiers) {
			const resolvedDep = resolveLocalModulePath(
				specifier,
				currentFile,
				srcDir,
				isRegularFile,
			);
			if (!resolvedDep) continue;
			let importers = importersOf.get(resolvedDep);
			if (!importers) {
				importers = new Set<string>();
				importersOf.set(resolvedDep, importers);
			}
			importers.add(currentFile);
			if (!visitedForward.has(resolvedDep)) {
				visitedForward.add(resolvedDep);
				forwardQueue.push(resolvedDep);
			}
		}
	}

	const reachesBrowserHarness = new Set<string>(harnessTargets);
	const reverseQueue = [...harnessTargets];
	let reverseHead = 0;
	while (reverseHead < reverseQueue.length) {
		const dep = reverseQueue[reverseHead];
		reverseHead += 1;
		const importers = importersOf.get(dep);
		if (!importers) continue;
		for (const importer of importers) {
			if (!reachesBrowserHarness.has(importer)) {
				reachesBrowserHarness.add(importer);
				reverseQueue.push(importer);
			}
		}
	}

	const matchedSpecs: string[] = [];
	for (const specAbsPath of specAbsPaths) {
		if (reachesBrowserHarness.has(specAbsPath)) {
			matchedSpecs.push(toPosixPath(relative(resolvedRoot, specAbsPath)));
		}
	}
	return matchedSpecs.sort();
}

export function buildVitestProjects(
	chromiumSpecFiles: readonly string[],
): TestProjectConfiguration[] {
	const chromiumServerSpecs = chromiumSpecFiles.filter(
		(specPath) => !isSvelteRunesSpecFile(specPath),
	);
	const chromiumRunesSpecs = chromiumSpecFiles.filter((specPath) =>
		isSvelteRunesSpecFile(specPath),
	);

	const projects: TestProjectConfiguration[] = [
		{
			extends: './vite.config.ts',
			test: {
				name: 'server',
				environment: 'node',
				hookTimeout: 10_000,
				testTimeout: 5_000,
				include: ['src/**/*.{test,spec}.{js,ts}'],
				exclude: ['src/**/*.svelte.{test,spec}.{js,ts}', ...chromiumServerSpecs],
			},
		},
		{
			extends: './vite.config.ts',
			ssr: {
				resolve: {
					conditions: ['browser'],
				},
			},
			test: {
				name: 'runes',
				environment: 'node',
				hookTimeout: 10_000,
				testTimeout: 5_000,
				server: {
					deps: {
						inline: [/^svelte(?:$|\/)/],
					},
				},
				include: ['src/**/*.svelte.{test,spec}.{js,ts}'],
				exclude: chromiumRunesSpecs,
			},
		},
	];

	if (chromiumServerSpecs.length > 0) {
		projects.push({
			extends: './vite.config.ts',
			test: {
				name: 'chromium',
				environment: 'node',
				fileParallelism: false,
				maxWorkers: 1,
				sequence: { groupOrder: 1 },
				hookTimeout: 45_000,
				testTimeout: 30_000,
				include: chromiumServerSpecs,
			},
		});
	}

	if (chromiumRunesSpecs.length > 0) {
		projects.push({
			extends: './vite.config.ts',
			ssr: {
				resolve: {
					conditions: ['browser'],
				},
			},
			test: {
				name: 'chromium-runes',
				environment: 'node',
				fileParallelism: false,
				maxWorkers: 1,
				sequence: { groupOrder: 1 },
				hookTimeout: 45_000,
				testTimeout: 30_000,
				server: {
					deps: {
						inline: [/^svelte(?:$|\/)/],
					},
				},
				include: chromiumRunesSpecs,
			},
		});
	}

	return projects;
}

const CHROMIUM_SPEC_FILES = process.env.VITEST ? discoverChromiumSpecFiles(CONFIG_DIR) : [];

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
		projects: buildVitestProjects(CHROMIUM_SPEC_FILES)
	}
});
