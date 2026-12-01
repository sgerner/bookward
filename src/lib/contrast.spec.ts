import { existsSync, readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import {
	DEFAULT_THEME,
	THEMES,
	loadThemeCss,
	type SkeletonThemeName,
} from './theme';

type Oklab = { L: number; a: number; b: number };
type Mode = 'light' | 'dark';

const WHITE: Oklab = { L: 1, a: 0, b: 0 };
const BLACK: Oklab = { L: 0, a: 0, b: 0 };

function parseHexToOklab(hex: string): Oklab {
	const normalized = hex.replace('#', '');
	const r = parseInt(normalized.slice(0, 2), 16) / 255;
	const g = parseInt(normalized.slice(2, 4), 16) / 255;
	const b = parseInt(normalized.slice(4, 6), 16) / 255;
	const toLin = (c: number) => (c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4));
	const lr = toLin(r);
	const lg = toLin(g);
	const lb = toLin(b);
	const l = Math.cbrt(0.4122214708 * lr + 0.5363325363 * lg + 0.0514459929 * lb);
	const m = Math.cbrt(0.2119034982 * lr + 0.6806995451 * lg + 0.1073969566 * lb);
	const s = Math.cbrt(0.0883024619 * lr + 0.2817188376 * lg + 0.6299787005 * lb);
	return {
		L: 0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s,
		a: 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s,
		b: 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s,
	};
}

function splitTopLevelArgs(input: string): string[] {
	const parts: string[] = [];
	let depth = 0;
	let start = 0;
	for (let i = 0; i < input.length; i += 1) {
		const ch = input[i];
		if (ch === '(') depth += 1;
		else if (ch === ')') depth -= 1;
		else if (ch === ',' && depth === 0) {
			parts.push(input.slice(start, i).trim());
			start = i + 1;
		}
	}
	parts.push(input.slice(start).trim());
	return parts;
}

function resolveColorExpr(expr: string, vars: Record<string, string>, mode: Mode): Oklab {
	const trimmed = expr.replace(/\s+/g, ' ').trim();
	if (trimmed === 'white') return WHITE;
	if (trimmed === 'black') return BLACK;
	if (/^#[0-9a-f]{6}$/i.test(trimmed)) return parseHexToOklab(trimmed);

	if (trimmed.startsWith('var(') && trimmed.endsWith(')')) {
		const varName = trimmed.slice(4, -1).trim();
		const target = vars[varName];
		if (target) return resolveColorExpr(target, vars, mode);
		if (varName === '--color-surface-50-950') {
			return resolveColorExpr(
				mode === 'light' ? 'var(--color-surface-50)' : 'var(--color-surface-950)',
				vars,
				mode,
			);
		}
		throw new Error(`Unknown CSS variable ${varName}`);
	}

	if (trimmed.startsWith('light-dark(') && trimmed.endsWith(')')) {
		const [lightExpr, darkExpr] = splitTopLevelArgs(trimmed.slice('light-dark('.length, -1));
		return resolveColorExpr(mode === 'light' ? lightExpr : darkExpr, vars, mode);
	}

	if (trimmed.startsWith('color-mix(') && trimmed.endsWith(')')) {
		const [space, firstArg, secondArg] = splitTopLevelArgs(trimmed.slice('color-mix('.length, -1));
		if (space.toLowerCase() !== 'in oklab') {
			throw new Error(`Unsupported color-mix space: ${space}`);
		}
		const parseWeighted = (arg: string): { color: Oklab; weight?: number } => {
			const match = arg.match(/^(.*)\s+([0-9.]+)%$/);
			if (!match) return { color: resolveColorExpr(arg, vars, mode) };
			return {
				color: resolveColorExpr(match[1].trim(), vars, mode),
				weight: parseFloat(match[2]) / 100,
			};
		};
		const first = parseWeighted(firstArg);
		const second = parseWeighted(secondArg);
		const w1 = first.weight ?? 1 - (second.weight ?? 0.5);
		const w2 = second.weight ?? 1 - w1;
		return {
			L: first.color.L * w1 + second.color.L * w2,
			a: first.color.a * w1 + second.color.a * w2,
			b: first.color.b * w1 + second.color.b * w2,
		};
	}

	const relativeOklchClampMatch = trimmed.match(
		/^oklch\(\s*from\s+(.+?)\s+clamp\(\s*0\s*,\s*\(\s*([0-9.]+)\s*-\s*l\s*\)\s*\*\s*([0-9.]+)\s*,\s*1\s*\)\s+0\s+0\s*\)$/i,
	);
	if (relativeOklchClampMatch) {
		const origin = resolveColorExpr(relativeOklchClampMatch[1].trim(), vars, mode);
		const threshold = parseFloat(relativeOklchClampMatch[2]);
		const scale = parseFloat(relativeOklchClampMatch[3]);
		const L = Math.max(0, Math.min(1, (threshold - origin.L) * scale));
		return { L, a: 0, b: 0 };
	}

	const oklchMatch = trimmed.match(
		/^oklch\(\s*([0-9.]+|none)(%?)\s+([0-9.]+|none)\s+([0-9.]+|none)(?:deg)?(?:\s*\/\s*[0-9.%]+)?\s*\)$/i,
	);
	if (oklchMatch) {
		let L = oklchMatch[1] === 'none' ? 0 : parseFloat(oklchMatch[1]);
		if (oklchMatch[2] === '%') L /= 100;
		const C = oklchMatch[3] === 'none' ? 0 : parseFloat(oklchMatch[3]);
		const H = ((oklchMatch[4] === 'none' ? 0 : parseFloat(oklchMatch[4])) * Math.PI) / 180;
		return { L, a: C * Math.cos(H), b: C * Math.sin(H) };
	}

	throw new Error(`Unsupported color expression: ${trimmed}`);
}

function relativeLuminance({ L, a, b }: Oklab): number {
	const l_ = L + 0.3963377774 * a + 0.2158037573 * b;
	const m_ = L - 0.1055613458 * a - 0.0638541728 * b;
	const s_ = L - 0.0894841775 * a - 1.291485548 * b;
	const l = l_ * l_ * l_;
	const m = m_ * m_ * m_;
	const s = s_ * s_ * s_;
	const r = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s;
	const g = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s;
	const bl = -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s;
	const toSrgb = (c: number) => {
		const clamped = Math.max(0, Math.min(1, c));
		return clamped <= 0.0031308 ? 12.92 * clamped : 1.055 * Math.pow(clamped, 1 / 2.4) - 0.055;
	};
	const toLin = (c: number) => (c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4));
	return (
		0.2126 * toLin(toSrgb(r)) +
		0.7152 * toLin(toSrgb(g)) +
		0.0722 * toLin(toSrgb(bl))
	);
}

function contrastRatio(c1: Oklab, c2: Oklab): number {
	const lum1 = relativeLuminance(c1);
	const lum2 = relativeLuminance(c2);
	return (Math.max(lum1, lum2) + 0.05) / (Math.min(lum1, lum2) + 0.05);
}

function oklabToClampedSrgb({ L, a, b }: Oklab): [number, number, number] {
	const l_ = L + 0.3963377774 * a + 0.2158037573 * b;
	const m_ = L - 0.1055613458 * a - 0.0638541728 * b;
	const s_ = L - 0.0894841775 * a - 1.291485548 * b;
	const l = l_ * l_ * l_;
	const m = m_ * m_ * m_;
	const s = s_ * s_ * s_;
	const r = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s;
	const g = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s;
	const bl = -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s;
	const toSrgb = (c: number) => {
		const clamped = Math.max(0, Math.min(1, c));
		return clamped <= 0.0031308 ? 12.92 * clamped : 1.055 * Math.pow(clamped, 1 / 2.4) - 0.055;
	};
	return [toSrgb(r), toSrgb(g), toSrgb(bl)];
}

function mixSrgbAlphaOklab(base: Oklab, overlay: Oklab, alpha: number): Oklab {
	const [br, bg, bb] = oklabToClampedSrgb(base);
	const [or, og, ob] = oklabToClampedSrgb(overlay);
	const w = Math.max(0, Math.min(1, alpha));
	const toHex = (c: number) =>
		Math.round(Math.max(0, Math.min(1, c)) * 255)
			.toString(16)
			.padStart(2, '0');
	const r = br * (1 - w) + or * w;
	const g = bg * (1 - w) + og * w;
	const b = bb * (1 - w) + ob * w;
	return parseHexToOklab(`#${toHex(r)}${toHex(g)}${toHex(b)}`);
}

function mixOklabWeight(first: Oklab, second: Oklab, secondWeight: number): Oklab {
	const w2 = Math.max(0, Math.min(1, secondWeight));
	const w1 = 1 - w2;
	return {
		L: first.L * w1 + second.L * w2,
		a: first.a * w1 + second.a * w2,
		b: first.b * w1 + second.b * w2,
	};
}

function parseCssVars(css: string): Record<string, string> {
	const vars: Record<string, string> = {};
	for (const match of css.matchAll(/(--[a-z0-9-]+)\s*:\s*([^;]+);/gi)) {
		vars[match[1]] = match[2].trim();
	}
	return vars;
}

function expandLocalImports(filePath: string, seen = new Set<string>()): string {
	const resolvedPath = resolve(filePath);
	if (seen.has(resolvedPath) || !existsSync(resolvedPath)) return '';
	seen.add(resolvedPath);
	const raw = readFileSync(resolvedPath, 'utf8');
	return raw.replace(/@import\s+['"](\.[^'"]+)['"]\s*;/g, (_match, relPath: string) => {
		const importedPath = resolve(dirname(resolvedPath), relPath);
		return expandLocalImports(importedPath, seen);
	});
}

function classifySelector(
	sel: string,
	theme: SkeletonThemeName,
): { scope: 'global' | 'theme'; mode: Mode | 'both' } | null {
	const normalized = sel.replace(/\s+/g, '');
	const themeAttrs = [`[data-theme='${theme}']`, `[data-theme="${theme}"]`];

	if (normalized === ':root' || normalized === '[data-theme]') {
		return { scope: 'global', mode: 'both' };
	}
	if (normalized === ':root.dark' || normalized === '.dark' || normalized === '[data-theme].dark') {
		return { scope: 'global', mode: 'dark' };
	}
	if (normalized === ':root:not(.dark)' || normalized === '[data-theme]:not(.dark)') {
		return { scope: 'global', mode: 'light' };
	}

	for (const attr of themeAttrs) {
		if (normalized === attr || normalized === `:root${attr}`) {
			return { scope: 'theme', mode: 'both' };
		}
		if (normalized === `${attr}.dark` || normalized === `:root${attr}.dark`) {
			return { scope: 'theme', mode: 'dark' };
		}
		if (normalized === `${attr}:not(.dark)` || normalized === `:root${attr}:not(.dark)`) {
			return { scope: 'theme', mode: 'light' };
		}
	}
	return null;
}

export function parseScopedCssVars(
	css: string,
	theme: SkeletonThemeName,
	mode: Mode,
	scopeFilter: 'all' | 'global' | 'theme' = 'all',
): Record<string, string> {
	const stripped = css.replace(/\/\*[\s\S]*?\*\//g, '');
	const vars: Record<string, string> = {};
	for (const block of stripped.matchAll(/([^{}]+)\{([^{}]+)\}/g)) {
		const selectors = block[1]
			.split(',')
			.map((part) => part.trim())
			.filter(Boolean);
		const matches = selectors.some((sel) => {
			const match = classifySelector(sel, theme);
			if (!match) return false;
			if (scopeFilter !== 'all' && match.scope !== scopeFilter) return false;
			return match.mode === 'both' || match.mode === mode;
		});
		if (matches) {
			Object.assign(vars, parseCssVars(block[2]));
		}
	}
	return vars;
}

const layoutCssPath = join(process.cwd(), 'src/routes/layout.css');
const layoutCss = readFileSync(layoutCssPath, 'utf8');
const expandedLayoutCss = expandLocalImports(layoutCssPath);
const semanticVars = parseScopedCssVars(expandedLayoutCss, DEFAULT_THEME, 'light');

async function loadThemeVars(theme: SkeletonThemeName, mode: Mode): Promise<Record<string, string>> {
	const rawThemeCss = readFileSync(
		join(process.cwd(), `node_modules/@skeletonlabs/skeleton/src/themes/${theme}.css`),
		'utf8',
	);
	const resolvedThemeCss = theme !== DEFAULT_THEME ? await loadThemeCss(theme) : null;
	return {
		...parseScopedCssVars(rawThemeCss, theme, mode),
		...parseScopedCssVars(expandedLayoutCss, theme, mode, 'global'),
		...(resolvedThemeCss ? parseScopedCssVars(resolvedThemeCss, theme, mode) : {}),
		...parseScopedCssVars(expandedLayoutCss, theme, mode, 'theme'),
	};
}

const themeModePairs = THEMES.flatMap((theme) => [
	{ theme: theme.id, mode: 'light' as const },
	{ theme: theme.id, mode: 'dark' as const },
]);

describe('WCAG 2.2 non-text and focus contrast across all 48 theme-mode pairs', () => {
	it('defines semantic border, focus, switch, and star tokens in layout.css without bundling extra themes', () => {
		expect(themeModePairs).toHaveLength(48);
		for (const token of [
			'--control-border',
			'--focus-ring-inner',
			'--focus-ring-swatch-inner',
			'--focus-ring-outer',
			'--switch-track-off',
			'--switch-thumb-off',
			'--switch-thumb-on',
			'--switch-track-primary',
			'--switch-track-secondary',
			'--switch-track-tertiary',
			'--star-idle-fg',
			'--star-idle-border',
			'--star-active-fg',
			'--star-active-border',
			'--star-active-bg',
		]) {
			expect(semanticVars[token], `missing ${token} in layout.css`).toBeTruthy();
		}
		expect(layoutCss).toContain('.input-ghost');
		expect(layoutCss).toContain('.input:has(.input-ghost:focus)');
		expect(layoutCss).toContain('.focus-ring:not(:disabled):focus-visible');
		expect(layoutCss).toContain('.focus-ring-inset:not(:disabled):focus-visible');
		expect(layoutCss).toContain('forced-color-adjust: none');
		expect(layoutCss).toContain('inset 0 0 0 2px Highlight');
		expect(layoutCss).toContain('inset 0 0 0 4px Canvas');
		expect(layoutCss).not.toContain("a[href]");
		expect(layoutCss).not.toContain('button:not(.input-ghost)');
	});

	it('resolves mode-scoped :root[data-theme] and .dark calibrated overrides in cascade order', async () => {
		const sampleCalibration = `
			:root { --color-surface-50: #f0f0f0; }
			:root.dark { --color-surface-950: #101010; }
			:root[data-theme="sahara"] { --color-surface-50: #faecee; }
			:root[data-theme="sahara"].dark { --color-surface-950: #260b0f; }
		`;
		const lightVars = parseScopedCssVars(sampleCalibration, 'sahara', 'light');
		const darkVars = parseScopedCssVars(sampleCalibration, 'sahara', 'dark');
		expect(lightVars['--color-surface-50']).toBe('#faecee');
		expect(lightVars['--color-surface-950']).toBeUndefined();
		expect(darkVars['--color-surface-950']).toBe('#260b0f');

		const saharaVars = await loadThemeVars('sahara', 'dark');
		expect(saharaVars['--control-border']).toBeTruthy();
		expect(saharaVars['--color-primary-500']).toBeTruthy();
		expect(saharaVars['--color-root-bg-dark']).not.toBe('var(--color-surface-950)');
		expect(saharaVars['--color-surface-contrast-50-950']).toBeTruthy();
	});

	it.each(themeModePairs)(
		'achieves >= 3:1 resting control borders across surfaces in $theme ($mode)',
		async ({ theme, mode }) => {
			const vars = await loadThemeVars(theme, mode);
			const border = resolveColorExpr('var(--control-border)', vars, mode);
			const surfaces =
				mode === 'light'
					? ['var(--color-root-bg-light)', 'var(--color-surface-50)', 'var(--color-surface-100)', 'var(--color-surface-200)']
					: ['var(--color-root-bg-dark)', 'var(--color-surface-950)', 'var(--color-surface-900)', 'var(--color-surface-800)'];

			for (const surfaceExpr of surfaces) {
				const surface = resolveColorExpr(surfaceExpr, vars, mode);
				expect(contrastRatio(border, surface)).toBeGreaterThanOrEqual(3);
			}
		},
	);

	it.each(themeModePairs)(
		'achieves >= 3:1 switch track boundaries, active/inactive states, and thumb contrast in $theme ($mode)',
		async ({ theme, mode }) => {
			const vars = await loadThemeVars(theme, mode);
			const border = resolveColorExpr('var(--control-border)', vars, mode);
			const trackOff = resolveColorExpr('var(--switch-track-off)', vars, mode);
			const thumbOff = resolveColorExpr('var(--switch-thumb-off)', vars, mode);
			const thumbOn = resolveColorExpr('var(--switch-thumb-on)', vars, mode);
			const surface = resolveColorExpr('var(--color-surface-50-950)', vars, mode);
			const rootBg = resolveColorExpr(
				mode === 'light' ? 'var(--color-root-bg-light)' : 'var(--color-root-bg-dark)',
				vars,
				mode,
			);

			expect(contrastRatio(border, surface)).toBeGreaterThanOrEqual(3);
			expect(contrastRatio(border, trackOff)).toBeGreaterThanOrEqual(3);
			expect(contrastRatio(thumbOff, trackOff)).toBeGreaterThanOrEqual(3);

			for (const role of ['primary', 'secondary', 'tertiary'] as const) {
				const trackOn = resolveColorExpr(`var(--switch-track-${role})`, vars, mode);
				expect(contrastRatio(trackOn, surface)).toBeGreaterThanOrEqual(3);
				expect(contrastRatio(trackOn, rootBg)).toBeGreaterThanOrEqual(3);
				expect(contrastRatio(trackOn, trackOff)).toBeGreaterThanOrEqual(3);
				expect(contrastRatio(thumbOn, trackOn)).toBeGreaterThanOrEqual(3);
			}
		},
	);

	it.each(themeModePairs)(
		'achieves >= 3:1 active and idle star glyphs and borders in $theme ($mode)',
		async ({ theme, mode }) => {
			const vars = await loadThemeVars(theme, mode);
			const dialogSurface = resolveColorExpr('var(--color-surface-50-950)', vars, mode);
			const idleFg = resolveColorExpr('var(--star-idle-fg)', vars, mode);
			const idleBorder = resolveColorExpr('var(--star-idle-border)', vars, mode);
			const idleBg = resolveColorExpr('var(--star-idle-bg)', vars, mode);
			const activeFg = resolveColorExpr('var(--star-active-fg)', vars, mode);
			const activeBorder = resolveColorExpr('var(--star-active-border)', vars, mode);
			const activeBg = resolveColorExpr('var(--star-active-bg)', vars, mode);

			expect(contrastRatio(idleFg, idleBg)).toBeGreaterThanOrEqual(3);
			expect(contrastRatio(idleBorder, dialogSurface)).toBeGreaterThanOrEqual(3);
			expect(contrastRatio(activeFg, activeBg)).toBeGreaterThanOrEqual(3);
			expect(contrastRatio(activeBorder, dialogSurface)).toBeGreaterThanOrEqual(3);
		},
	);

	it.each(themeModePairs)(
		'achieves >= 3:1 two-color focus contrast against surfaces, tonal cards, secondary chips, and ThemePicker active swatches in $theme ($mode)',
		async ({ theme, mode }) => {
			const vars = await loadThemeVars(theme, mode);
			const focusInner = resolveColorExpr('var(--focus-ring-inner)', vars, mode);
			const swatchFocusInner = resolveColorExpr('var(--focus-ring-swatch-inner)', vars, mode);
			const focusOuter = resolveColorExpr('var(--focus-ring-outer)', vars, mode);
			const dialogSurface = resolveColorExpr('var(--color-surface-50-950)', vars, mode);
			const rootBg = resolveColorExpr(
				mode === 'light' ? 'var(--color-root-bg-light)' : 'var(--color-root-bg-dark)',
				vars,
				mode,
			);
			const activeSwatchFill = resolveColorExpr('var(--color-primary-500)', vars, mode);
			const secondaryFilled = resolveColorExpr('var(--color-secondary-500)', vars, mode);

			expect(contrastRatio(focusInner, focusOuter)).toBeGreaterThanOrEqual(3);
			expect(contrastRatio(focusOuter, dialogSurface)).toBeGreaterThanOrEqual(3);
			expect(contrastRatio(focusOuter, rootBg)).toBeGreaterThanOrEqual(3);
			expect(contrastRatio(swatchFocusInner, activeSwatchFill)).toBeGreaterThanOrEqual(3);
			expect(contrastRatio(focusInner, secondaryFilled)).toBeGreaterThanOrEqual(3);

			for (const tonalToken of [
				'var(--color-warning-50-950)',
				'var(--color-error-50-950)',
				'var(--color-success-50-950)',
				'var(--color-secondary-50-950)',
			] as const) {
				const tonalBg = resolveColorExpr(tonalToken, vars, mode);
				expect(contrastRatio(focusOuter, tonalBg)).toBeGreaterThanOrEqual(3);
			}
		},
	);

	it('enforces calibrated paired role utilities, capped shell glow weights, underlined tonal toggles, and calibrated login-submit stops in templates', () => {
		const mainPage = readFileSync(join(process.cwd(), 'src/routes/+page.svelte'), 'utf8');
		const loginPage = readFileSync(join(process.cwd(), 'src/routes/login/+page.svelte'), 'utf8');

		// No uncalibrated -500-300 text or hover utilities remain in +page.svelte:
		expect(mainPage).not.toMatch(/text-(?:primary|secondary|tertiary|success|warning|error|surface)-500-300/);
		expect(mainPage).toContain('hover:text-secondary-800-200');
		expect(mainPage).toContain('hover:text-tertiary-800-200');

		// Sticky shell `before:` and `after:` ambient glows stay within <= 30% calibrated envelope:
		const stickyShellMatch = mainPage.match(/data-sticky-shell[\s\S]{0,1400}?<header/);
		expect(stickyShellMatch?.[0]).toBeTruthy();
		const shellChunk = stickyShellMatch![0];
		const shellWeights = [
			...shellChunk.matchAll(/--color-(?:primary|secondary|tertiary)-500\)[_\s]+([0-9.]+)%/g),
		].map((m) => Number.parseFloat(m[1]));
		expect(shellWeights.length).toBeGreaterThanOrEqual(5);
		for (const weight of shellWeights) {
			expect(weight).toBeLessThanOrEqual(30);
		}

		// Interactive toggles inside tonal cards preserve visible underlines without sole reliance on color:
		expect(mainPage).toContain('decoration-current/60');
		expect(mainPage).toMatch(/underline decoration-current\/60 underline-offset-4[\s\S]{0,500}?Read full summary/);
		expect(mainPage).toMatch(/underline decoration-current\/60 underline-offset-4[^>]*>\s*Reading details/);
		expect(mainPage).toMatch(/underline decoration-current\/60 underline-offset-4[^>]*>\{rationaleLabel\}/);

		// `.login-submit` uses calibrated rest/hover tokens instead of uncalibrated `brightness(...)` filter:
		expect(loginPage).toContain('--login-submit-fg');
		expect(loginPage).toContain('--login-submit-stop-1');
		expect(loginPage).toContain('--login-submit-hover-stop-1');
		expect(loginPage).toContain('filter: none');
		expect(loginPage).not.toContain('brightness(');
		expect(layoutCss).toContain('prefers-reduced-motion: reduce');
		expect(loginPage).toContain('forced-colors: active');
	});

	it.each(themeModePairs)(
		'achieves >= 4.5:1 normal-text contrast for warning/hover paired tokens, tonal 8% card overlays, shell glows, and .login-submit midpoints in $theme ($mode)',
		async ({ theme, mode }) => {
			const vars = await loadThemeVars(theme, mode);
			const surfaceBg = resolveColorExpr('var(--color-surface-50-950)', vars, mode);
			const rootBg = resolveColorExpr(
				mode === 'light' ? 'var(--color-root-bg-light)' : 'var(--color-root-bg-dark)',
				vars,
				mode,
			);
			const primary500 = resolveColorExpr('var(--color-primary-500)', vars, mode);
			const secondary500 = resolveColorExpr('var(--color-secondary-500)', vars, mode);
			const tertiary500 = resolveColorExpr('var(--color-tertiary-500)', vars, mode);

			const glowBackgrounds = [
				surfaceBg,
				rootBg,
				mixOklabWeight(rootBg, primary500, 0.3),
				mixOklabWeight(rootBg, secondary500, 0.26),
				mixOklabWeight(rootBg, tertiary500, 0.23),
				mixSrgbAlphaOklab(mixSrgbAlphaOklab(rootBg, primary500, 0.22), primary500, 0.09),
				mixSrgbAlphaOklab(mixSrgbAlphaOklab(rootBg, tertiary500, 0.19), secondary500, 0.08),
			];

			for (const token of [
				'var(--color-surface-700-300)',
				'var(--color-warning-700-300)',
				'var(--color-secondary-800-200)',
				'var(--color-tertiary-800-200)',
				'var(--color-error-700-300)',
				'var(--color-success-700-300)',
			]) {
				const fg = resolveColorExpr(token, vars, mode);
				for (const bg of glowBackgrounds) {
					expect(contrastRatio(fg, bg)).toBeGreaterThanOrEqual(4.5);
				}
			}

			for (const tonalRole of ['warning', 'error', 'success', 'primary', 'secondary', 'tertiary'] as const) {
				const tonalBg = resolveColorExpr(`var(--color-${tonalRole}-50-950)`, vars, mode);
				const tonalFg = resolveColorExpr(`var(--color-${tonalRole}-950-50)`, vars, mode);
				for (const accent of [primary500, secondary500, tertiary500]) {
					expect(contrastRatio(tonalFg, mixSrgbAlphaOklab(tonalBg, accent, 0.08))).toBeGreaterThanOrEqual(
						4.5,
					);
				}
			}

			const loginFg = resolveColorExpr('var(--login-submit-fg)', vars, mode);
			for (const prefix of ['--login-submit-stop', '--login-submit-hover-stop'] as const) {
				const s1 = resolveColorExpr(`var(${prefix}-1)`, vars, mode);
				const s2 = resolveColorExpr(`var(${prefix}-2)`, vars, mode);
				const s3 = resolveColorExpr(`var(${prefix}-3)`, vars, mode);
				for (const [a, b] of [
					[s1, s2],
					[s2, s3],
				] as const) {
					for (const t of [0, 0.25, 0.5, 0.75, 1]) {
						expect(contrastRatio(loginFg, mixSrgbAlphaOklab(a, b, t))).toBeGreaterThanOrEqual(4.5);
						expect(contrastRatio(loginFg, mixOklabWeight(a, b, t))).toBeGreaterThanOrEqual(4.5);
					}
				}
			}
		},
	);
});
