import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { compile } from '@tailwindcss/node';
import { createRawSnippet } from 'svelte';
import { parse, type AST } from 'svelte/compiler';
import { render } from 'svelte/server';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { THEMES } from '#lib/theme.js';
import ChipToggle, { nextChipPressed } from './ChipToggle.svelte';
import RadioGroup, { type RadioItemState } from './RadioGroup.svelte';
import SegmentedTabs from './SegmentedTabs.svelte';
import SwitchControl, { nextSwitchChecked } from './SwitchControl.svelte';
import ThemePicker from './ThemePicker.svelte';
import ToggleButtonGroup from './ToggleButtonGroup.svelte';
import { CdpBrowserSession, compileSvelteClientBundle } from './svelte-dom-test-harness';

type AstElement = {
	type: 'RegularElement' | 'Component';
	name: string;
	start: number;
	end: number;
	attributes: Array<{
		type: string;
		name?: string;
		value?: true | Array<{ type?: string; data?: string }> | { type?: string };
	}>;
};

function collectAstElements(node: unknown): AstElement[] {
	if (!node || typeof node !== 'object') return [];
	const record = node as Record<string, unknown>;
	const found: AstElement[] = [];
	if (
		(record.type === 'RegularElement' || record.type === 'Component') &&
		typeof record.name === 'string'
	) {
		found.push({
			type: record.type,
			name: record.name,
			start: (record.start as number) ?? 0,
			end: (record.end as number) ?? 0,
			attributes: (record.attributes as AstElement['attributes']) ?? [],
		});
	}
	for (const [key, value] of Object.entries(record)) {
		if (key === 'attributes') continue;
		if (Array.isArray(value)) {
			for (const child of value) found.push(...collectAstElements(child));
		} else if (value && typeof value === 'object') {
			found.push(...collectAstElements(value));
		}
	}
	return found;
}

function getStaticAttr(el: AstElement, name: string): string | undefined {
	const attr = el.attributes.find((item) => item.type === 'Attribute' && item.name === name);
	if (!attr) return undefined;
	if (attr.value === true || !Array.isArray(attr.value)) return '';
	return attr.value.map((part) => part.data ?? '').join('');
}

function collectText(nodes: AST.TemplateNode[]): string {
	let out = '';
	for (const node of nodes) {
		if (node.type === 'Text') out += node.data;
		else if ('fragment' in node && node.fragment?.nodes) {
			out += collectText(node.fragment.nodes);
		}
	}
	return out;
}

function findElements(nodes: AST.TemplateNode[], tagName: string): AST.RegularElement[] {
	const found: AST.RegularElement[] = [];
	for (const node of nodes) {
		if (node.type === 'RegularElement' && node.name === tagName) found.push(node);
		if ('fragment' in node && node.fragment?.nodes) {
			found.push(...findElements(node.fragment.nodes, tagName));
		}
	}
	return found;
}

async function compileSharedSelectorLayoutCss(): Promise<string> {
	const stylesheetPath = join(process.cwd(), 'src/routes/layout.css');
	const stylesheet = readFileSync(stylesheetPath, 'utf8');
	const compiler = await compile(stylesheet, {
		base: dirname(stylesheetPath),
		from: stylesheetPath,
		onDependency: () => undefined,
	});
	return compiler.build([
		'focus-ring',
		'focus-ring-inset',
		'btn',
		'btn-sm',
		'btn-reflow',
		'badge',
		'badge-sm',
		'preset-filled-primary-500',
		'preset-filled-secondary-500',
		'preset-tonal-secondary',
		'preset-tonal-surface',
		'text-surface-700-300',
		'font-semibold',
		'font-normal',
		'inline-flex',
		'items-center',
		'gap-1',
		'gap-1.5',
		'gap-2',
		'flex',
		'flex-wrap',
		'min-h-8',
		'min-w-8',
		'min-h-9',
		'min-h-10',
		'min-h-11',
		'px-2',
		'px-2.5',
		'px-3',
		'py-1.5',
		'pb-2',
		'p-1',
		'p-1.5',
		'p-2',
		'sr-only',
		'relative',
	]);
}

describe('ChipToggle primitive', () => {
	it('renders inactive and active aria-pressed states with matching Skeleton fill classes, shared .focus-ring, labelledBy support, and forced-colors rules', () => {
		const chipSource = readFileSync(
			fileURLToPath(new URL('./ChipToggle.svelte', import.meta.url)),
			'utf8',
		);
		expect(chipSource).toContain("focusClass = 'focus-ring'");
		expect(chipSource).not.toContain(':focus-visible');
		expect(chipSource).toContain('border: 2px solid var(--control-border-strong, currentColor)');
		expect(chipSource).toContain('border: 2px solid Highlight');
		expect(chipSource).toContain('background-color: Highlight');
		expect(chipSource).toContain('color: HighlightText');
		expect(chipSource).toContain('#lib/motion.js');
		expect(chipSource).not.toMatch(/function\s+motionDuration\b/);
		expect(chipSource).not.toContain('prefers-reduced-motion');

		const inactive = render(ChipToggle, {
			props: {
				pressed: false,
				label: 'Science Fiction',
				ariaLabel: 'Science Fiction filter',
			},
		});
		expect(inactive.body).toContain('type="button"');
		expect(inactive.body).toContain('aria-label="Science Fiction filter"');
		expect(inactive.body).toContain('aria-pressed="false"');
		expect(inactive.body).toContain('data-pressed="false"');
		expect(inactive.body).toContain('preset-tonal-secondary');
		expect(inactive.body).toContain('font-normal');
		expect(inactive.body).toContain('focus-ring');
		expect(inactive.body).not.toContain('tabindex=');
		expect(inactive.body).not.toContain('font-semibold');
		expect(inactive.body).not.toContain('<svg');
		expect(inactive.body).not.toContain('preset-filled-secondary-500');
		expect(inactive.body).not.toContain('focus-visible:outline-secondary-500');

		const active = render(ChipToggle, {
			props: {
				pressed: true,
				label: 'Science Fiction',
				ariaLabelledBy: 'genre-chip-label',
				ariaDescribedBy: 'genre-chip-desc',
				tabIndex: 0,
			},
		});
		expect(active.body).toContain('aria-pressed="true"');
		expect(active.body).toContain('data-pressed="true"');
		expect(active.body).toContain('aria-labelledby="genre-chip-label"');
		expect(active.body).toContain('aria-describedby="genre-chip-desc"');
		expect(active.body).toContain('tabindex="0"');
		expect(active.body).toContain('preset-filled-secondary-500');
		expect(active.body).toContain('font-semibold');
		expect(active.body).toContain('focus-ring');
		expect(active.body).toContain('<svg');
		expect(active.body).toContain('aria-hidden="true"');
		expect(active.body).not.toContain('preset-tonal-secondary');
		expect(active.body).not.toContain('focus-visible:outline-secondary-500');

		expect(nextChipPressed(false)).toBe(true);
		expect(nextChipPressed(true)).toBe(false);
	});

	it('wires shared two-color .focus-ring and .focus-ring-inset classes without single-color 500 outlines on card controls', () => {
		const coverTriggerSource = readFileSync(
			fileURLToPath(new URL('./BookCoverTrigger.svelte', import.meta.url)),
			'utf8',
		);
		const chipToggleSource = readFileSync(
			fileURLToPath(new URL('./ChipToggle.svelte', import.meta.url)),
			'utf8',
		);
		const pageSource = readFileSync(
			fileURLToPath(new URL('../../routes/+page.svelte', import.meta.url)),
			'utf8',
		);

		expect(coverTriggerSource).toContain('focus-ring-inset');
		expect(chipToggleSource).toContain("focusClass = 'focus-ring'");

		for (const [label, source] of [
			['BookCoverTrigger.svelte', coverTriggerSource],
			['ChipToggle.svelte', chipToggleSource],
			['+page.svelte', pageSource],
		] as const) {
			expect(
				source,
				`${label} must not use single-color 500 focus outlines`,
			).not.toMatch(/focus-visible:outline-(primary|secondary|tertiary|success|warning|error|surface)-500\b/);
		}

		const synopsisButtons = collectAstElements(parse(pageSource, { modern: true }).fragment).filter(
			(el) =>
				el.type === 'RegularElement' &&
				el.name === 'button' &&
				el.attributes.some(
					(attr) => attr.type === 'Attribute' && attr.name === 'aria-controls',
				) &&
				pageSource.slice(el.start, el.end).includes('Read full summary'),
		);
		expect(synopsisButtons).toHaveLength(1);
		expect(getStaticAttr(synopsisButtons[0], 'class')).toContain('focus-ring');
	});
});

describe('ToggleButtonGroup, RadioGroup, and SegmentedTabs shared component reuse', () => {
	it('composes ToggleButtonGroup out of ChipToggle, rovingFocus, and shared .focus-ring without raw <button> or duplicate <style> blocks', () => {
		const groupSource = readFileSync(
			fileURLToPath(new URL('./ToggleButtonGroup.svelte', import.meta.url)),
			'utf8',
		);
		const groupElements = collectAstElements(parse(groupSource, { modern: true }).fragment);
		expect(
			groupElements.filter((el) => el.type === 'Component' && el.name === 'ChipToggle'),
		).toHaveLength(1);
		expect(
			groupElements.filter((el) => el.type === 'RegularElement' && el.name === 'button'),
		).toEqual([]);
		expect(groupSource).toContain('#lib/actions/roving-focus.js');
		expect(groupSource).toContain("focusClass = 'focus-ring'");
		expect(groupSource).not.toContain('<style');
		expect(groupSource).not.toContain('prefers-reduced-motion');

		const rendered = render(ToggleButtonGroup, {
			props: {
				labelledBy: 'history-filter-heading',
				describedBy: 'history-filter-hint',
				value: 'read',
				options: [
					{ value: 'all', label: 'All' },
					{ value: 'maybe_later', label: 'Maybe later' },
					{ value: 'rejected', label: 'Passed', disabled: true },
					{ value: 'read', label: 'Read (35)' },
				],
			},
		});
		expect(rendered.body).toContain('role="group"');
		expect(rendered.body).toContain('aria-labelledby="history-filter-heading"');
		expect(rendered.body).toContain('aria-describedby="history-filter-hint"');
		expect(rendered.body).not.toContain('aria-label=');
		expect(rendered.body.match(/aria-pressed="true"/g)).toHaveLength(1);
		expect(rendered.body.match(/aria-pressed="false"/g)).toHaveLength(3);
		expect(rendered.body.match(/tabindex="0"/g)).toHaveLength(1);
		expect(rendered.body.match(/tabindex="-1"/g)).toHaveLength(3);
		expect(rendered.body.match(/<svg\b/g)).toHaveLength(1);
		expect(rendered.body).toContain('chip-toggle');
		expect(rendered.body).toContain('btn-reflow');
		expect(rendered.body).toContain('focus-ring');
		expect(rendered.body).toContain('font-semibold preset-filled-primary-500');

		// Ensure the Read button's textContent (parsed via Svelte AST) starts with "Read (" without duplicate text cues
		const buttons = findElements(parse(rendered.body, { modern: true }).fragment.nodes, 'button');
		expect(buttons).toHaveLength(4);
		const readButtonText = collectText(buttons[3]!.fragment.nodes).trim();
		expect(readButtonText).toBe('Read (35)');
		expect(readButtonText.startsWith('Read (')).toBe(true);
	});

	it('renders default labeled button radios in RadioGroup with shared .focus-ring and forced-colors rules when custom snippet is omitted', () => {
		const radioSource = readFileSync(
			fileURLToPath(new URL('./RadioGroup.svelte', import.meta.url)),
			'utf8',
		);
		expect(radioSource).toContain("focusClass = 'focus-ring'");
		expect(radioSource).not.toContain(':focus-visible');
		expect(radioSource).toContain('border: 2px solid Highlight');
		expect(radioSource).toContain('background-color: Highlight');
		expect(radioSource).toContain('color: HighlightText');

		const rendered = render(RadioGroup, {
			props: {
				label: 'When did you read this book?',
				value: true,
				items: [
					{ value: false, label: 'Finished recently' },
					{ value: true, label: 'Read in the past' },
				],
			},
		});
		expect(rendered.body).toContain('When did you read this book?');
		expect(rendered.body).toContain('role="radiogroup"');
		expect(rendered.body).toMatch(/aria-labelledby="[^"]+"/);
		expect(rendered.body.match(/role="radio"/g)).toHaveLength(2);
		expect(rendered.body.match(/aria-checked="true"/g)).toHaveLength(1);
		expect(rendered.body.match(/aria-checked="false"/g)).toHaveLength(1);
		expect(rendered.body.match(/tabindex="0"/g)).toHaveLength(1);
		expect(rendered.body.match(/tabindex="-1"/g)).toHaveLength(1);
		expect(rendered.body).toContain('focus-ring');
		expect(rendered.body).toContain('font-semibold preset-filled-primary-500');
	});

	it('renders SegmentedTabs with single roving tabindex="0", shared .focus-ring, space-separated counts, and forced-colors bar preservation', () => {
		const tabsSource = readFileSync(
			fileURLToPath(new URL('./SegmentedTabs.svelte', import.meta.url)),
			'utf8',
		);
		expect(tabsSource).not.toContain('opacity-');
		expect(tabsSource).toContain("focusClass = 'focus-ring'");
		expect(tabsSource).not.toContain(':focus-visible');
		expect(tabsSource).toContain('height: 2px');
		expect(tabsSource).toContain('border: 2px solid var(--control-border-strong, currentColor)');
		expect(tabsSource).toContain('border: 2px solid Highlight');
		expect(tabsSource).toContain('forced-color-adjust: none');
		expect(tabsSource).toContain('background-color: HighlightText');
		expect(tabsSource).toContain('#lib/motion.js');
		expect(tabsSource).not.toMatch(/function\s+motionDuration\b/);
		expect(tabsSource).not.toContain('prefers-reduced-motion');

		const rendered = render(SegmentedTabs, {
			props: {
				labelledBy: 'source-lifecycle-heading',
				idPrefix: 'source-tab',
				panelId: 'source-filter-panel',
				value: 'permanent',
				tabs: [
					{ value: 'all', label: 'All', count: 5 },
					{ value: 'permanent', label: 'Permanent', count: 3 },
					{ value: 'one_time', label: 'One-time', count: 2 },
				],
			},
		});
		expect(rendered.body).toContain('role="tablist"');
		expect(rendered.body).toContain('aria-labelledby="source-lifecycle-heading"');
		expect(rendered.body).not.toContain('aria-label=');
		expect(rendered.body.match(/role="tab"/g)).toHaveLength(3);
		expect(rendered.body.match(/aria-selected="true"/g)).toHaveLength(1);
		expect(rendered.body.match(/aria-selected="false"/g)).toHaveLength(2);
		expect(rendered.body.match(/tabindex="0"/g)).toHaveLength(1);
		expect(rendered.body.match(/tabindex="-1"/g)).toHaveLength(2);
		expect(rendered.body).toContain('id="source-tab-permanent"');
		expect(rendered.body).toContain('aria-controls="source-filter-panel"');
		expect(rendered.body).toContain('focus-ring');
		expect(rendered.body.match(/\bsegmented-tab-bar\b/g)).toHaveLength(1);
		expect(rendered.body).not.toContain('opacity-70');

		const tabButtons = findElements(parse(rendered.body, { modern: true }).fragment.nodes, 'button');
		expect(tabButtons.map((btn) => collectText(btn.fragment.nodes).trim())).toEqual([
			'All 5',
			'Permanent 3',
			'One-time 2',
		]);
	});
});

describe('Selector primitives accessible names, forced colors, and keyboard navigation in Chromium', () => {
	let selectorSession: CdpBrowserSession;

	beforeAll(async () => {
		const [bundle, layoutCss] = await Promise.all([
			compileSvelteClientBundle({
				entryFile: 'src/lib/components/__virtual_selectors_entry.ts',
				files: {
					'src/lib/components/__virtual_SelectorHost.svelte': `
						<script lang="ts">
							import ChipToggle from './ChipToggle.svelte';
							import RadioGroup from './RadioGroup.svelte';
							import SegmentedTabs from './SegmentedTabs.svelte';
							import ThemePicker from './ThemePicker.svelte';
							import ToggleButtonGroup from './ToggleButtonGroup.svelte';

							let genrePressed = $state(false);
							let labelledChipPressed = $state(true);
							let historical = $state<boolean | null>(false);
							let filterValue = $state<string>('all');
							let sourceTab = $state<'all' | 'permanent' | 'archived' | 'one_time'>('all');
							let manualTab = $state<'recent' | 'top'>('recent');
						</script>

						<button id="before-selectors" type="button">Before</button>

						<div id="chip-wrap">
							<ChipToggle
								bind:pressed={genrePressed}
								label="Science Fiction"
								ariaLabel="Science Fiction filter"
							/>
						</div>

						<div id="labelled-chip-wrap">
							<span id="shelf-chip-label">Fantasy</span>
							<span id="shelf-chip-desc">Include shelf</span>
							<ChipToggle
								bind:pressed={labelledChipPressed}
								label="Fantasy"
								ariaLabelledBy="shelf-chip-label"
								ariaDescribedBy="shelf-chip-desc"
							/>
							<ChipToggle
								pressed={false}
								disabled={true}
								label="Disabled chip"
							/>
						</div>

						<div id="radio-timing-wrap">
							<p id="timing-heading">When did you read this book?</p>
							<p id="timing-desc">Choose completion timing</p>
							<RadioGroup
								labelledBy="timing-heading"
								describedBy="timing-desc"
								clearable={true}
								bind:value={historical}
								items={[
									{ value: false, label: 'Finished recently', description: 'Just finished' },
									{ value: 'locked', label: 'Unavailable option', disabled: true },
									{ value: true, label: 'Read in the past', description: 'Backlog read' },
								]}
							/>
						</div>

						<div id="toggle-group-wrap">
							<h3 id="history-filter-heading">Filter history</h3>
							<ToggleButtonGroup
								labelledBy="history-filter-heading"
								bind:value={filterValue}
								options={[
									{ value: 'all', label: 'All' },
									{ value: 'maybe_later', label: 'Maybe later' },
									{ value: 'disabled_opt', label: 'Locked filter', disabled: true },
									{ value: 'read', label: 'Read (35)' },
								]}
							/>
						</div>

						<div id="tabs-wrap">
							<h3 id="sources-lifecycle-heading">Filter sources by lifecycle</h3>
							<SegmentedTabs
								labelledBy="sources-lifecycle-heading"
								idPrefix="source-tab"
								panelId="source-filter-panel"
								bind:value={sourceTab}
								tabs={[
									{ value: 'all', label: 'All', count: 5 },
									{ value: 'permanent', label: 'Permanent', count: 3 },
									{ value: 'archived', label: 'Archived', count: 0, disabled: true },
									{ value: 'one_time', label: 'One-time', count: 2 },
								]}
							/>
						</div>

						<div id="manual-tabs-wrap">
							<SegmentedTabs
								label="Sort feed items"
								idPrefix="manual-tab"
								selectOnMove={false}
								bind:value={manualTab}
								tabs={[
									{ value: 'recent', label: 'Recent', count: 4 },
									{ value: 'top', label: 'Top matched', count: 9 },
								]}
							/>
						</div>

						<div id="appearance-wrap">
							<ThemePicker compact={false} />
						</div>

						<button id="after-selectors" type="button">After</button>
					`,
					'src/lib/components/__virtual_selectors_entry.ts': `
						import { flushSync, mount } from 'svelte';
						import SelectorHost from './__virtual_SelectorHost.svelte';

						mount(SelectorHost, { target: document.getElementById('app')! });
						(window as unknown as { __flush: typeof flushSync }).__flush = flushSync;
					`,
				},
			}),
			compileSharedSelectorLayoutCss(),
		]);
		selectorSession = await CdpBrowserSession.launch();
		await selectorSession.loadBundle({
			js: bundle.js,
			css: `${layoutCss}\n${bundle.css}`,
		});
	}, 45_000);

	afterAll(async () => {
		await selectorSession?.close();
	});

	it('exposes clean accessible names and descriptions without duplicate checkmark announcements or concatenated tab counts', async () => {
		const chipAx = await selectorSession.getAxSummary('#chip-wrap button');
		expect(chipAx).toMatchObject({
			role: 'button',
			name: 'Science Fiction filter',
		});

		const labelledChipAx = await selectorSession.getAxSummary(
			'#labelled-chip-wrap button:not(:disabled)',
		);
		expect(labelledChipAx).toMatchObject({
			role: 'button',
			name: 'Fantasy',
			description: 'Include shelf',
		});

		const timingGroupAx = await selectorSession.getAxSummary(
			'#radio-timing-wrap [role="radiogroup"]',
		);
		expect(timingGroupAx).toMatchObject({
			role: 'radiogroup',
			name: 'When did you read this book?',
			description: 'Choose completion timing',
		});
		const recentRadioAx = await selectorSession.getAxSummary(
			'#radio-timing-wrap [role="radio"][aria-checked="true"]',
		);
		expect(recentRadioAx).toMatchObject({
			role: 'radio',
			name: 'Finished recently',
			description: 'Just finished',
			checked: 'true',
		});

		const toggleGroupAx = await selectorSession.getAxSummary('#toggle-group-wrap [role="group"]');
		expect(toggleGroupAx).toMatchObject({
			role: 'group',
			name: 'Filter history',
		});
		const readFilterAx = await selectorSession.getAxSummary(
			'#toggle-group-wrap button:nth-of-type(4)',
		);
		expect(readFilterAx.name).toBe('Read (35)');

		const tablistAx = await selectorSession.getAxSummary('#tabs-wrap [role="tablist"]');
		expect(tablistAx).toMatchObject({
			role: 'tablist',
			name: 'Filter sources by lifecycle',
		});
		const allTabAx = await selectorSession.getAxSummary('#source-tab-all');
		const permanentTabAx = await selectorSession.getAxSummary('#source-tab-permanent');
		const oneTimeTabAx = await selectorSession.getAxSummary('#source-tab-one_time');
		expect(allTabAx.name).toBe('All 5');
		expect(permanentTabAx.name).toBe('Permanent 3');
		expect(oneTimeTabAx.name).toBe('One-time 2');

		const manualTablistAx = await selectorSession.getAxSummary(
			'#manual-tabs-wrap [role="tablist"]',
		);
		expect(manualTablistAx).toMatchObject({
			role: 'tablist',
			name: 'Sort feed items',
		});

		// Open ThemePicker and verify Color mode and Theme palette radiogroup/radio accessible names
		await selectorSession.evaluate(`
			(() => {
				document.querySelector('#appearance-wrap button[aria-label="Choose appearance"]').click();
				window.__flush();
			})()
		`);
		const modeGroupAx = await selectorSession.getAxSummary(
			'#appearance-wrap [role="radiogroup"][aria-labelledby="appearance-color-mode-legend"]',
		);
		const themeGroupAx = await selectorSession.getAxSummary(
			'#appearance-wrap [role="radiogroup"][aria-labelledby="appearance-theme-legend"]',
		);
		const systemRadioAx = await selectorSession.getAxSummary(
			'#appearance-wrap [aria-labelledby="appearance-color-mode-legend"] [role="radio"]:nth-of-type(1)',
		);
		const darkRadioAx = await selectorSession.getAxSummary(
			'#appearance-wrap [aria-labelledby="appearance-color-mode-legend"] [role="radio"][aria-checked="true"]',
		);
		const cerberusRadioAx = await selectorSession.getAxSummary(
			'#appearance-wrap [aria-labelledby="appearance-theme-legend"] [role="radio"][aria-checked="true"]',
		);
		expect(modeGroupAx).toMatchObject({ role: 'radiogroup', name: 'Color mode' });
		expect(themeGroupAx).toMatchObject({ role: 'radiogroup', name: 'Theme' });
		expect(systemRadioAx).toMatchObject({
			role: 'radio',
			name: 'System',
			description: 'Follow your device',
			checked: 'false',
		});
		expect(darkRadioAx).toMatchObject({
			role: 'radio',
			name: 'Dark',
			description: 'Low light',
			checked: 'true',
		});
		expect(cerberusRadioAx).toMatchObject({
			role: 'radio',
			name: 'Use Cerberus theme',
			checked: 'true',
		});
	});

	it('handles keyboard navigation, disabled item skipping, manual vs automatic activation, and focusout tab-stop recovery', async () => {
		const pressKey = async (key: string, code = key, windowsVirtualKeyCode = 0) => {
			await selectorSession.send('Input.dispatchKeyEvent', {
				type: 'keyDown',
				key,
				code,
				windowsVirtualKeyCode,
				...(key === 'Enter' ? { text: '\r', unmodifiedText: '\r' } : {}),
			});
			await selectorSession.send('Input.dispatchKeyEvent', {
				type: 'keyUp',
				key,
				code,
				windowsVirtualKeyCode,
			});
			await selectorSession.evaluate('window.__flush()');
		};

		// 1. ChipToggle Space activation via real keyboard input
		await selectorSession.evaluate(`document.querySelector('#chip-wrap button').focus()`);
		await pressKey(' ', 'Space', 32);
		const chipPressedAfterSpace = await selectorSession.evaluate<{
			pressed: string | null;
			borderWidth: string;
			hasCheckSvg: boolean;
		}>(`
			(() => {
				const btn = document.querySelector('#chip-wrap button');
				return {
					pressed: btn.getAttribute('aria-pressed'),
					borderWidth: getComputedStyle(btn).borderTopWidth,
					hasCheckSvg: Boolean(btn.querySelector('svg')),
				};
			})()
		`);
		expect(chipPressedAfterSpace).toEqual({
			pressed: 'true',
			borderWidth: '2px',
			hasCheckSvg: true,
		});
		expect((await selectorSession.getAxSummary('#chip-wrap button')).name).toBe(
			'Science Fiction filter',
		);

		// 2. RadioGroup default button radios: ArrowRight skips disabled middle option, Space selects, focusout restores checked tab-stop
		await selectorSession.evaluate(
			`document.querySelector('#radio-timing-wrap [role="radio"][tabindex="0"]').focus()`,
		);
		await pressKey('ArrowRight', 'ArrowRight', 39);
		const radioAfterArrow = await selectorSession.evaluate<{
			focusedText: string;
			checkedIndex: number;
			tabIndices: string[];
		}>(`
			(() => {
				const radios = Array.from(document.querySelectorAll('#radio-timing-wrap [role="radio"]'));
				return {
					focusedText: document.activeElement?.textContent?.trim() ?? '',
					checkedIndex: radios.findIndex((r) => r.getAttribute('aria-checked') === 'true'),
					tabIndices: radios.map((r) => r.getAttribute('tabindex') ?? ''),
				};
			})()
		`);
		// selectOnMove=false: focus skipped disabled index 1 -> index 2 ("Read in the past"), selection still index 0 until Space
		expect(radioAfterArrow).toEqual({
			focusedText: 'Read in the past',
			checkedIndex: 0,
			tabIndices: ['-1', '-1', '0'],
		});

		// Focusout without pressing Space restores tabindex="0" to checked index 0
		await selectorSession.evaluate(`document.getElementById('before-selectors').focus()`);
		const radioTabIndicesAfterFocusOut = await selectorSession.evaluate<string[]>(`
			Array.from(document.querySelectorAll('#radio-timing-wrap [role="radio"]')).map((r) => r.getAttribute('tabindex') ?? '')
		`);
		expect(radioTabIndicesAfterFocusOut).toEqual(['0', '-1', '-1']);

		// Re-focus, ArrowRight -> Space selects index 2 ("Read in the past")
		await selectorSession.evaluate(
			`document.querySelector('#radio-timing-wrap [role="radio"][tabindex="0"]').focus()`,
		);
		await pressKey('ArrowRight', 'ArrowRight', 39);
		await pressKey(' ', 'Space', 32);
		const radioAfterSpace = await selectorSession.evaluate<{
			checkedIndex: number;
			tabIndices: string[];
		}>(`
			(() => {
				const radios = Array.from(document.querySelectorAll('#radio-timing-wrap [role="radio"]'));
				return {
					checkedIndex: radios.findIndex((r) => r.getAttribute('aria-checked') === 'true'),
					tabIndices: radios.map((r) => r.getAttribute('tabindex') ?? ''),
				};
			})()
		`);
		expect(radioAfterSpace).toEqual({
			checkedIndex: 2,
			tabIndices: ['-1', '-1', '0'],
		});

		// 3. ToggleButtonGroup (ChipToggle + rovingFocus): End skips disabled option to 'Read (35)', Enter activates, ArrowLeft skips disabled option back to 'Maybe later', focusout restores 'Read (35)'
		await selectorSession.evaluate(
			`document.querySelector('#toggle-group-wrap button[tabindex="0"]').focus()`,
		);
		await pressKey('End', 'End', 35);
		await pressKey('Enter', 'Enter', 13);
		await pressKey('ArrowLeft', 'ArrowLeft', 37);
		const toggleDuringArrow = await selectorSession.evaluate<{
			focusedText: string;
			pressedStates: Array<string | null>;
			tabIndices: string[];
		}>(`
			(() => {
				const buttons = Array.from(document.querySelectorAll('#toggle-group-wrap button'));
				return {
					focusedText: document.activeElement?.textContent?.trim() ?? '',
					pressedStates: buttons.map((b) => b.getAttribute('aria-pressed')),
					tabIndices: buttons.map((b) => b.getAttribute('tabindex') ?? ''),
				};
			})()
		`);
		expect(toggleDuringArrow).toEqual({
			focusedText: 'Maybe later',
			pressedStates: ['false', 'false', 'false', 'true'],
			tabIndices: ['-1', '0', '-1', '-1'],
		});

		await selectorSession.evaluate(`document.getElementById('after-selectors').focus()`);
		const toggleAfterFocusOut = await selectorSession.evaluate<string[]>(`
			Array.from(document.querySelectorAll('#toggle-group-wrap button')).map((b) => b.getAttribute('tabindex') ?? '')
		`);
		expect(toggleAfterFocusOut).toEqual(['-1', '-1', '-1', '0']);

		// 4. SegmentedTabs: automatic activation skips disabled 'archived' tab on ArrowRight, End, Home
		await selectorSession.evaluate(`document.getElementById('source-tab-all').focus()`);
		await pressKey('ArrowRight', 'ArrowRight', 39);
		await pressKey('ArrowRight', 'ArrowRight', 39);
		const tabsAfterSkipDisabled = await selectorSession.evaluate<{
			activeId: string;
			selectedIds: string[];
			tabStops: string[];
			barCount: number;
		}>(`
			(() => {
				const tabs = Array.from(document.querySelectorAll('#tabs-wrap [role="tab"]'));
				return {
					activeId: document.activeElement?.id ?? '',
					selectedIds: tabs.filter((t) => t.getAttribute('aria-selected') === 'true').map((t) => t.id),
					tabStops: tabs.map((t) => t.getAttribute('tabindex') ?? ''),
					barCount: document.querySelectorAll('#tabs-wrap .segmented-tab-bar').length,
				};
			})()
		`);
		expect(tabsAfterSkipDisabled).toEqual({
			activeId: 'source-tab-one_time',
			selectedIds: ['source-tab-one_time'],
			tabStops: ['-1', '-1', '-1', '0'],
			barCount: 1,
		});

		await pressKey('Home', 'Home', 36);
		const tabsAfterHome = await selectorSession.evaluate<{
			activeId: string;
			selectedIds: string[];
		}>(`
			(() => {
				const tabs = Array.from(document.querySelectorAll('#tabs-wrap [role="tab"]'));
				return {
					activeId: document.activeElement?.id ?? '',
					selectedIds: tabs.filter((t) => t.getAttribute('aria-selected') === 'true').map((t) => t.id),
				};
			})()
		`);
		expect(tabsAfterHome).toEqual({
			activeId: 'source-tab-all',
			selectedIds: ['source-tab-all'],
		});

		// 5. SegmentedTabs manual mode (selectOnMove=false): ArrowRight moves focus without changing aria-selected, focusout restores tabindex="0" to selected tab
		await selectorSession.evaluate(`document.getElementById('manual-tab-recent').focus()`);
		await pressKey('ArrowRight', 'ArrowRight', 39);
		const manualDuringArrow = await selectorSession.evaluate<{
			activeId: string;
			selectedId: string;
			tabStops: string[];
		}>(`
			(() => {
				const tabs = Array.from(document.querySelectorAll('#manual-tabs-wrap [role="tab"]'));
				return {
					activeId: document.activeElement?.id ?? '',
					selectedId: tabs.find((t) => t.getAttribute('aria-selected') === 'true')?.id ?? '',
					tabStops: tabs.map((t) => t.getAttribute('tabindex') ?? ''),
				};
			})()
		`);
		expect(manualDuringArrow).toEqual({
			activeId: 'manual-tab-top',
			selectedId: 'manual-tab-recent',
			tabStops: ['-1', '0'],
		});

		await selectorSession.evaluate(`document.getElementById('after-selectors').focus()`);
		const manualAfterFocusOut = await selectorSession.evaluate<string[]>(`
			Array.from(document.querySelectorAll('#manual-tabs-wrap [role="tab"]')).map((t) => t.getAttribute('tabindex') ?? '')
		`);
		expect(manualAfterFocusOut).toEqual(['0', '-1']);
	});

	it('applies distinct Highlight, ButtonText, GrayText, swatch preservation, and focus-visible outlines under emulated forced-colors: active', async () => {
		await selectorSession.send('Emulation.setEmulatedMedia', {
			features: [{ name: 'forced-colors', value: 'active' }],
		});
		try {
			// Activate keyboard focus modality on active ChipToggle so :focus-visible matches
			await selectorSession.evaluate(`document.getElementById('before-selectors').focus()`);
			await selectorSession.send('Input.dispatchKeyEvent', {
				type: 'keyDown',
				key: 'Tab',
				code: 'Tab',
				windowsVirtualKeyCode: 9,
			});
			await selectorSession.send('Input.dispatchKeyEvent', {
				type: 'keyUp',
				key: 'Tab',
				code: 'Tab',
				windowsVirtualKeyCode: 9,
			});

			const forcedStyles = await selectorSession.evaluate<{
				mediaMatches: boolean;
				chipFocused: {
					forcedColorAdjust: string;
					borderWidth: string;
					bg: string;
					fg: string;
					outlineStyle: string;
					outlineWidth: string;
					outlineColor: string;
					boxShadow: string;
				};
				chipDisabled: {
					borderColor: string;
					fg: string;
				};
				radioIdle: { borderWidth: string; bg: string; fg: string; borderColor: string };
				radioActive: { forcedColorAdjust: string; borderWidth: string; bg: string; fg: string; borderColor: string };
				tabIdle: { borderWidth: string; bg: string; fg: string };
				tabActive: { forcedColorAdjust: string; borderWidth: string; bg: string; fg: string; barBg: string };
				pickerIdle: { borderWidth: string; bg: string; fg: string };
				pickerActive: { forcedColorAdjust: string; borderWidth: string; bg: string; fg: string };
				swatchBg: string;
			}>(`
				(() => {
					const chipFocusedEl = document.querySelector('#chip-wrap button');
					const chipFocusedCs = getComputedStyle(chipFocusedEl);
					const chipDisabledCs = getComputedStyle(document.querySelector('#labelled-chip-wrap button:disabled'));

					const radios = document.querySelectorAll('#radio-timing-wrap [role="radio"]');
					const radioIdleCs = getComputedStyle(radios[0]);
					const radioActiveCs = getComputedStyle(radios[2]);

					const tabActiveEl = document.querySelector('#tabs-wrap [role="tab"][aria-selected="true"]');
					const tabIdleEl = document.querySelector('#tabs-wrap [role="tab"][aria-selected="false"]:not(:disabled)');
					const tabActiveCs = getComputedStyle(tabActiveEl);
					const tabIdleCs = getComputedStyle(tabIdleEl);
					const barCs = getComputedStyle(tabActiveEl.querySelector('.segmented-tab-bar'));

					const pickerActiveCs = getComputedStyle(
						document.querySelector('#appearance-wrap [aria-labelledby="appearance-color-mode-legend"] [role="radio"][aria-checked="true"]'),
					);
					const pickerIdleCs = getComputedStyle(
						document.querySelector('#appearance-wrap [aria-labelledby="appearance-color-mode-legend"] [role="radio"][aria-checked="false"]'),
					);
					const swatchCellCs = getComputedStyle(document.querySelector('#appearance-wrap .theme-picker-swatch > span'));

					return {
						mediaMatches: window.matchMedia('(forced-colors: active)').matches,
						chipFocused: {
							forcedColorAdjust: chipFocusedCs.forcedColorAdjust,
							borderWidth: chipFocusedCs.borderTopWidth,
							bg: chipFocusedCs.backgroundColor,
							fg: chipFocusedCs.color,
							outlineStyle: chipFocusedCs.outlineStyle,
							outlineWidth: chipFocusedCs.outlineWidth,
							outlineColor: chipFocusedCs.outlineColor,
							boxShadow: chipFocusedCs.boxShadow,
						},
						chipDisabled: {
							borderColor: chipDisabledCs.borderTopColor,
							fg: chipDisabledCs.color,
						},
						radioIdle: {
							borderWidth: radioIdleCs.borderTopWidth,
							bg: radioIdleCs.backgroundColor,
							fg: radioIdleCs.color,
							borderColor: radioIdleCs.borderTopColor,
						},
						radioActive: {
							forcedColorAdjust: radioActiveCs.forcedColorAdjust,
							borderWidth: radioActiveCs.borderTopWidth,
							bg: radioActiveCs.backgroundColor,
							fg: radioActiveCs.color,
							borderColor: radioActiveCs.borderTopColor,
						},
						tabIdle: {
							borderWidth: tabIdleCs.borderTopWidth,
							bg: tabIdleCs.backgroundColor,
							fg: tabIdleCs.color,
						},
						tabActive: {
							forcedColorAdjust: tabActiveCs.forcedColorAdjust,
							borderWidth: tabActiveCs.borderTopWidth,
							bg: tabActiveCs.backgroundColor,
							fg: tabActiveCs.color,
							barBg: barCs.backgroundColor,
						},
						pickerIdle: {
							borderWidth: pickerIdleCs.borderTopWidth,
							bg: pickerIdleCs.backgroundColor,
							fg: pickerIdleCs.color,
						},
						pickerActive: {
							forcedColorAdjust: pickerActiveCs.forcedColorAdjust,
							borderWidth: pickerActiveCs.borderTopWidth,
							bg: pickerActiveCs.backgroundColor,
							fg: pickerActiveCs.color,
						},
						swatchBg: swatchCellCs.backgroundColor,
					};
				})()
			`);

			expect(forcedStyles.mediaMatches).toBe(true);
			// Active focused ChipToggle uses forced-color-adjust: none (preventing Canvas text backplates over Highlight), 2px Highlight border + Highlight fill + HighlightText fg + 2px solid Highlight focus outline
			expect(forcedStyles.chipFocused.forcedColorAdjust).toBe('none');
			expect(forcedStyles.chipFocused.borderWidth).toBe('2px');
			expect(forcedStyles.chipFocused.outlineStyle).toBe('solid');
			expect(forcedStyles.chipFocused.outlineWidth).toBe('2px');
			expect(forcedStyles.chipFocused.outlineColor).toBe(forcedStyles.chipFocused.bg);
			expect(forcedStyles.chipFocused.boxShadow).toBe('none');
			expect(forcedStyles.chipFocused.fg).not.toBe(forcedStyles.chipFocused.bg);

			// Disabled ChipToggle uses GrayText distinct from ButtonText
			expect(forcedStyles.chipDisabled.fg).not.toBe(forcedStyles.radioIdle.fg);
			expect(forcedStyles.chipDisabled.borderColor).toBe(forcedStyles.chipDisabled.fg);

			// RadioGroup idle (1px ButtonText/ButtonFace) vs active (2px Highlight/HighlightText, forced-color-adjust: none)
			expect(forcedStyles.radioIdle.borderWidth).toBe('1px');
			expect(forcedStyles.radioActive.forcedColorAdjust).toBe('none');
			expect(forcedStyles.radioActive.borderWidth).toBe('2px');
			expect(forcedStyles.radioActive.bg).not.toBe(forcedStyles.radioIdle.bg);
			expect(forcedStyles.radioActive.fg).not.toBe(forcedStyles.radioActive.bg);
			expect(forcedStyles.radioActive.borderColor).toBe(forcedStyles.radioActive.bg);

			// SegmentedTabs idle vs active + non-transparent HighlightText indicator bar
			expect(forcedStyles.tabIdle.borderWidth).toBe('1px');
			expect(forcedStyles.tabActive.forcedColorAdjust).toBe('none');
			expect(forcedStyles.tabActive.borderWidth).toBe('2px');
			expect(forcedStyles.tabActive.bg).toBe(forcedStyles.radioActive.bg);
			expect(forcedStyles.tabActive.barBg).toBe(forcedStyles.tabActive.fg);
			expect(forcedStyles.tabActive.barBg).not.toBe('rgba(0, 0, 0, 0)');

			// ThemePicker options + preserved palette swatches
			expect(forcedStyles.pickerIdle.borderWidth).toBe('1px');
			expect(forcedStyles.pickerActive.forcedColorAdjust).toBe('none');
			expect(forcedStyles.pickerActive.borderWidth).toBe('2px');
			expect(forcedStyles.pickerActive.bg).toBe(forcedStyles.radioActive.bg);
			expect(forcedStyles.pickerActive.fg).toBe(forcedStyles.radioActive.fg);
			expect(forcedStyles.swatchBg).not.toBe('rgba(0, 0, 0, 0)');
		} finally {
			await selectorSession.send('Emulation.setEmulatedMedia', {
				features: [{ name: 'forced-colors', value: 'none' }],
			});
		}
	});
});

describe('SwitchControl primitive', () => {
	it('renders a type="button" role="switch" with labelledby/describedby associations and hidden form input only when checked', () => {
		const switchSource = readFileSync(
			fileURLToPath(new URL('./SwitchControl.svelte', import.meta.url)),
			'utf8',
		);
		expect(switchSource).toContain('.switch-control.switch-control:not(:disabled):focus-visible');
		expect(switchSource).toContain('var(--focus-ring-outer)');

		const unchecked = render(SwitchControl, {
			props: {
				id: 'digest-enabled',
				name: 'enabled',
				checked: false,
				ariaLabelledBy: 'digest-enabled-label',
				ariaDescribedBy: 'digest-enabled-description',
			},
		});
		expect(unchecked.body).toContain('id="digest-enabled"');
		expect(unchecked.body).toContain('type="button"');
		expect(unchecked.body).toContain('role="switch"');
		expect(unchecked.body).toContain('aria-checked="false"');
		expect(unchecked.body).not.toContain('aria-label=');
		expect(unchecked.body).toContain('aria-labelledby="digest-enabled-label"');
		expect(unchecked.body).toContain('aria-describedby="digest-enabled-description"');
		expect(unchecked.body).toContain('switch-control');
		expect(unchecked.body).not.toContain('<input');

		const checked = render(SwitchControl, {
			props: {
				id: 'digest-discord',
				name: 'channels',
				value: 'discord',
				checked: true,
				ariaLabelledBy: 'digest-discord-label',
				ariaDescribedBy: 'digest-discord-description',
			},
		});
		expect(checked.body).toContain('type="button"');
		expect(checked.body).toContain('role="switch"');
		expect(checked.body).toContain('aria-checked="true"');
		expect(checked.body).toContain('preset-filled-secondary-500');
		expect(checked.body).toContain('<input type="hidden" name="channels" value="discord"');

		const tertiary = render(SwitchControl, {
			props: {
				id: 'digest-email',
				name: 'channels',
				value: 'email',
				checked: true,
				ariaLabelledBy: 'digest-email-label',
				ariaDescribedBy: 'digest-email-description',
				activeClass: 'preset-filled-tertiary-500',
			},
		});
		expect(tertiary.body).toContain('preset-filled-tertiary-500');
		expect(tertiary.body).toContain('<input type="hidden" name="channels" value="email"');

		const disabled = render(SwitchControl, {
			props: {
				name: 'enabled',
				checked: true,
				disabled: true,
				ariaLabel: 'Enable weekly digest',
			},
		});
		expect(disabled.body).toContain('aria-checked="true"');
		expect(disabled.body).toContain('<input type="hidden" name="enabled" value="on" disabled');

		expect(nextSwitchChecked(false)).toBe(true);
		expect(nextSwitchChecked(true)).toBe(false);
	});
});

describe('SwitchControl real Svelte 5 client DOM interactions', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/__virtual_switch_entry.ts',
			files: {
				'src/lib/components/__virtual_SwitchHost.svelte': `
					<script lang="ts">
						import SwitchControl from './SwitchControl.svelte';

						let directChecked = $state(false);
						let derivedOverride = $state<boolean | null>(null);
						const derivedChecked = $derived(derivedOverride ?? false);
						let disabledChecked = $state(false);
						let busyChecked = $state(true);
						let busyPending = $state(false);
						let submitBusy = $state(false);
						let submitCount = $state(0);
						let toggleEvents = $state<boolean[]>([]);
					</script>

					<div id="discord-row">
						<label id="digest-discord-label" for="digest-discord">Discord</label>
						<p id="digest-discord-description">Post to a webhook</p>
						<SwitchControl
							id="digest-discord"
							name="channels"
							value="discord"
							ariaLabelledBy="digest-discord-label"
							ariaDescribedBy="digest-discord-description"
							bind:checked={directChecked}
							onToggle={(next) => toggleEvents.push(next)}
						/>
						<output id="direct-state">{String(directChecked)}:{toggleEvents.join(',')}</output>
					</div>

					<div id="fn-row">
						<label id="digest-only-new-label" for="digest-only-new">Only send new books</label>
						<p id="digest-only-new-description">Skip recommendations already included in a digest.</p>
						<SwitchControl
							id="digest-only-new"
							name="onlyNew"
							ariaLabelledBy="digest-only-new-label"
							ariaDescribedBy="digest-only-new-description"
							bind:checked={() => derivedChecked, (next) => (derivedOverride = next)}
						/>
						<output id="fn-state">{String(derivedChecked)}</output>
					</div>

					<div id="disabled-row">
						<label id="disabled-label" for="disabled-switch">Locked switch</label>
						<SwitchControl
							id="disabled-switch"
							name="locked"
							disabled={true}
							ariaLabelledBy="disabled-label"
							bind:checked={disabledChecked}
							onToggle={(next) => toggleEvents.push(next)}
						/>
						<output id="disabled-state">{String(disabledChecked)}</output>
					</div>

					<div id="busy-row">
						<SwitchControl
							id="busy-button-switch"
							ariaLabel="Busy toggle switch"
							busy={busyPending}
							bind:checked={busyChecked}
						/>
						<form
							id="busy-submit-form"
							onsubmit={(event) => {
								event.preventDefault();
								if (submitBusy) return;
								submitCount += 1;
								submitBusy = true;
							}}
						>
							<SwitchControl
								id="busy-submit-switch"
								type="submit"
								tone="primary"
								checked={true}
								busy={submitBusy}
								ariaLabel="Toggle Bookward demo books"
							/>
						</form>
						<button id="set-busy-btn" type="button" onclick={() => (busyPending = !busyPending)}>Toggle busy</button>
						<button id="clear-submit-busy-btn" type="button" onclick={() => (submitBusy = false)}>Clear submit busy</button>
						<output id="busy-state">{String(busyChecked)}:{submitCount}:{String(submitBusy)}</output>
					</div>
				`,
				'src/lib/components/__virtual_switch_entry.ts': `
					import { flushSync, mount } from 'svelte';
					import SwitchHost from './__virtual_SwitchHost.svelte';

					mount(SwitchHost, { target: document.getElementById('app')! });
					(window as unknown as { __flush: typeof flushSync }).__flush = flushSync;
				`,
			},
		});
		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
	}, 30_000);

	afterAll(async () => {
		await session?.close();
	});

	it('toggles aria-checked, hidden FormData inputs, bound checked state, and AXTree properties via button and label clicks', async () => {
		const initialAx = await session.getAxSummary('#digest-discord');
		expect(initialAx).toEqual({
			role: 'switch',
			name: 'Discord',
			description: 'Post to a webhook',
			checked: 'false',
		});

		const afterButtonClick = await session.evaluate<{
			ariaChecked: string | null;
			hasHiddenInput: boolean;
			output: string;
		}>(`
			(() => {
				const btn = document.getElementById('digest-discord');
				btn.click();
				window.__flush();
				const hidden = document.querySelector('#discord-row input[type="hidden"][name="channels"][value="discord"]');
				return {
					ariaChecked: btn.getAttribute('aria-checked'),
					hasHiddenInput: Boolean(hidden),
					output: document.getElementById('direct-state').textContent ?? '',
				};
			})()
		`);
		expect(afterButtonClick).toEqual({
			ariaChecked: 'true',
			hasHiddenInput: true,
			output: 'true:true',
		});

		const checkedAx = await session.getAxSummary('#digest-discord');
		expect(checkedAx.checked).toBe('true');

		// Clicking the associated <label for="digest-discord"> toggles back to false and removes hidden input
		const afterLabelClick = await session.evaluate<{
			ariaChecked: string | null;
			hasHiddenInput: boolean;
			output: string;
		}>(`
			(() => {
				const label = document.getElementById('digest-discord-label');
				label.click();
				window.__flush();
				const btn = document.getElementById('digest-discord');
				const hidden = document.querySelector('#discord-row input[type="hidden"]');
				return {
					ariaChecked: btn.getAttribute('aria-checked'),
					hasHiddenInput: Boolean(hidden),
					output: document.getElementById('direct-state').textContent ?? '',
				};
			})()
		`);
		expect(afterLabelClick).toEqual({
			ariaChecked: 'false',
			hasHiddenInput: false,
			output: 'false:true,false',
		});

		// Verify Svelte 5 getter/setter bind:checked={() => ..., (next) => ...} round-trips on label + button click
		const fnRoundTrip = await session.evaluate<{
			afterFirst: string;
			afterSecond: string;
		}>(`
			(() => {
				const label = document.getElementById('digest-only-new-label');
				const btn = document.getElementById('digest-only-new');
				label.click();
				window.__flush();
				const afterFirst = \`\${btn.getAttribute('aria-checked')}:\${document.getElementById('fn-state').textContent}\`;
				btn.click();
				window.__flush();
				const afterSecond = \`\${btn.getAttribute('aria-checked')}:\${document.getElementById('fn-state').textContent}\`;
				return { afterFirst, afterSecond };
			})()
		`);
		expect(fnRoundTrip).toEqual({
			afterFirst: 'true:true',
			afterSecond: 'false:false',
		});

		// Verify disabled switch ignores both button and label clicks
		const disabledResult = await session.evaluate<{
			ariaChecked: string | null;
			stateText: string;
			toggleLog: string;
		}>(`
			(() => {
				document.getElementById('disabled-switch').click();
				document.getElementById('disabled-label').click();
				window.__flush();
				return {
					ariaChecked: document.getElementById('disabled-switch').getAttribute('aria-checked'),
					stateText: document.getElementById('disabled-state').textContent ?? '',
					toggleLog: document.getElementById('direct-state').textContent ?? '',
				};
			})()
		`);
		expect(disabledResult).toEqual({
			ariaChecked: 'false',
			stateText: 'false',
			toggleLog: 'false:true,false',
		});

		// Verify busy={true} preserves keyboard focus, exposes aria-busy + aria-disabled without native disabled, and blocks duplicate clicks/submits
		const busyResult = await session.evaluate<{
			busyButtonFocused: boolean;
			busyButtonDisabled: boolean;
			busyButtonAriaDisabled: string | null;
			busyButtonAriaBusy: string | null;
			busyCheckedAfterWhileBusy: string | null;
			submitSwitchFocusedAfterFirstSubmit: boolean;
			submitSwitchDisabled: boolean;
			submitSwitchAriaDisabled: string | null;
			submitSwitchAriaBusy: string | null;
			busyStateOutput: string;
		}>(`
			(() => {
				const busyBtn = document.getElementById('busy-button-switch');
				const setBusyBtn = document.getElementById('set-busy-btn');
				setBusyBtn.click();
				window.__flush();
				busyBtn.focus();
				busyBtn.click();
				window.__flush();
				const busyButtonFocused = document.activeElement === busyBtn;
				const busyButtonDisabled = busyBtn.disabled;
				const busyButtonAriaDisabled = busyBtn.getAttribute('aria-disabled');
				const busyButtonAriaBusy = busyBtn.getAttribute('aria-busy');
				const busyCheckedAfterWhileBusy = busyBtn.getAttribute('aria-checked');

				const submitSwitch = document.getElementById('busy-submit-switch');
				submitSwitch.focus();
				submitSwitch.click();
				window.__flush();
				const submitSwitchFocusedAfterFirstSubmit = document.activeElement === submitSwitch;
				const submitSwitchDisabled = submitSwitch.disabled;
				const submitSwitchAriaDisabled = submitSwitch.getAttribute('aria-disabled');
				const submitSwitchAriaBusy = submitSwitch.getAttribute('aria-busy');
				// Attempt duplicate click while submitBusy is true
				submitSwitch.click();
				window.__flush();
				return {
					busyButtonFocused,
					busyButtonDisabled,
					busyButtonAriaDisabled,
					busyButtonAriaBusy,
					busyCheckedAfterWhileBusy,
					submitSwitchFocusedAfterFirstSubmit,
					submitSwitchDisabled,
					submitSwitchAriaDisabled,
					submitSwitchAriaBusy,
					busyStateOutput: document.getElementById('busy-state').textContent ?? '',
				};
			})()
		`);
		expect(busyResult).toEqual({
			busyButtonFocused: true,
			busyButtonDisabled: false,
			busyButtonAriaDisabled: 'true',
			busyButtonAriaBusy: 'true',
			busyCheckedAfterWhileBusy: 'true',
			submitSwitchFocusedAfterFirstSubmit: true,
			submitSwitchDisabled: false,
			submitSwitchAriaDisabled: 'true',
			submitSwitchAriaBusy: 'true',
			busyStateOutput: 'true:1:true',
		});

		// Verify real keyboard Space/Enter activation, repeated press suppression while busy, and recovery after busy clears
		await session.evaluate(`
			(() => {
				document.getElementById('clear-submit-busy-btn').click();
				window.__flush();
				document.getElementById('busy-submit-switch').focus();
			})()
		`);
		await session.pressKey(' ');
		// Repeated Space and Enter while submitBusy is true must be suppressed while retaining focus
		await session.pressKey(' ');
		await session.pressKey('Enter');

		const keyboardWhileBusy = await session.evaluate<{
			focused: boolean;
			focusVisible: boolean;
			busyStateOutput: string;
		}>(`
			(() => {
				window.__flush();
				const submitSwitch = document.getElementById('busy-submit-switch');
				return {
					focused: document.activeElement === submitSwitch,
					focusVisible: submitSwitch.matches(':focus-visible'),
					busyStateOutput: document.getElementById('busy-state').textContent ?? '',
				};
			})()
		`);
		expect(keyboardWhileBusy).toEqual({
			focused: true,
			focusVisible: true,
			busyStateOutput: 'true:2:true',
		});

		// Recover from pending failure (submitBusy -> false) while keeping keyboard focus on the switch, then retry via Enter
		await session.evaluate(`
			(() => {
				document.getElementById('clear-submit-busy-btn').click();
				window.__flush();
				document.getElementById('busy-submit-switch').focus();
			})()
		`);
		await session.pressKey('Enter');
		const afterRetry = await session.evaluate<string>(`
			(() => {
				window.__flush();
				return document.getElementById('busy-state').textContent ?? '';
			})()
		`);
		expect(afterRetry).toBe('true:3:true');
	});
});

describe('RadioGroup primitive', () => {
	const radioButtonSnippet = createRawSnippet<[unknown, RadioItemState, number]>(
		(entry, radio) => ({
			render: () =>
				`<button type="button" role="radio" aria-checked="${radio().checked}" tabindex="${radio().tabIndex}">${String(entry())}</button>`,
		}),
	);

	it('exposes a single tabindex="0" stop across all 24 Skeleton theme palettes', () => {
		const { body } = render(RadioGroup, {
			props: {
				items: THEMES.map((theme) => theme.id),
				value: 'cerberus',
				labelledBy: 'appearance-theme-legend',
				columns: 2,
				item: radioButtonSnippet,
			},
		});

		expect(body).toContain('role="radiogroup"');
		expect(body).toContain('aria-labelledby="appearance-theme-legend"');
		expect(body.match(/role="radio"/g)).toHaveLength(24);
		expect(body.match(/aria-checked="true"/g)).toHaveLength(1);
		expect(body.match(/aria-checked="false"/g)).toHaveLength(23);
		expect(body.match(/tabindex="0"/g)).toHaveLength(1);
		expect(body.match(/tabindex="-1"/g)).toHaveLength(23);
		expect(body).toContain('aria-checked="true" tabindex="0">cerberus</button>');
	});

	it('places the single tabindex="0" stop on the first radio when an optional rating is cleared', () => {
		const unrated = render(RadioGroup, {
			props: {
				items: [1, 2, 3, 4, 5],
				value: null,
				labelledBy: 'mark-read-rating-label',
				describedBy: 'rating-fractional-note',
				busy: true,
				columns: 1,
				selectOnMove: true,
				clearable: true,
				item: radioButtonSnippet,
			},
		});

		expect(unrated.body).toContain('aria-labelledby="mark-read-rating-label"');
		expect(unrated.body).toContain('aria-describedby="rating-fractional-note"');
		expect(unrated.body).toContain('aria-busy="true"');
		expect(unrated.body.match(/aria-checked="true"/g)).toBeNull();
		expect(unrated.body.match(/aria-checked="false"/g)).toHaveLength(5);
		expect(unrated.body.match(/tabindex="0"/g)).toHaveLength(1);
		expect(unrated.body.match(/tabindex="-1"/g)).toHaveLength(4);
		expect(unrated.body).toContain('aria-checked="false" tabindex="0">1</button>');
	});
});

describe('StarRating and ThemePicker real Svelte 5 client DOM & AXTree interactions', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/__virtual_radiogroup_entry.ts',
			files: {
				'src/lib/components/__virtual_RadioHost.svelte': `
					<script lang="ts">
						import StarRating from './StarRating.svelte';
						import ModalDialog from './ModalDialog.svelte';
						import RadioGroup from './RadioGroup.svelte';
						import SegmentedTabs from './SegmentedTabs.svelte';
						import ThemePicker from './ThemePicker.svelte';
						import ToggleButtonGroup from './ToggleButtonGroup.svelte';
						import {
							createReadingHistoryRatingController,
							effectiveBookRating,
						} from '#lib/reading-history-ratings.js';
						import { tick } from 'svelte';

						let fractionalRating = $state<number | null>(4.5);
						let unratedRating = $state<number | null>(null);
						let ratingBusy = $state(false);
						let commitLog = $state<Array<number | null>>([]);

						// Existing read with arbitrary lossless imported fractional rating (3.33) + controller rollback
						let serverImportedRating = $state<number | null>(3.33);
						let historyOverrides = $state<Record<number, number | null>>({});
						let shouldFailSave = $state(false);
						let savedHistoryPayloads = $state<Array<number | null>>([]);
						const importedItem = $derived({
							id: 22,
							title: 'Imported Decimal Book',
							rating: effectiveBookRating(22, serverImportedRating, historyOverrides),
						});
						const historyController = createReadingHistoryRatingController({
							saveRating: async (_id, nextRating) => {
								if (shouldFailSave) {
									throw new Error('Simulated save failure');
								}
								savedHistoryPayloads.push(nextRating);
								serverImportedRating = nextRating;
								return nextRating;
							},
							onStateChange: (state) => {
								historyOverrides = state.overrides;
							},
							afterDomUpdate: () => tick(),
						});

						// New read (Mark Read modal flow)
						let markReadOpen = $state(false);
						let markReadRating = $state<number | null>(0);
						let submittedNewRatings = $state<string[]>([]);
						function openMarkRead() {
							markReadOpen = true;
							markReadRating = 0;
						}
						function closeMarkRead() {
							markReadOpen = false;
							markReadRating = 0;
						}
						function submitMarkReadForm(event: SubmitEvent & { currentTarget: HTMLFormElement }) {
							event.preventDefault();
							const fd = new FormData(event.currentTarget);
							submittedNewRatings.push(String(fd.get('rating') ?? ''));
							closeMarkRead();
						}

						// Focused Svelte 5 teardown + filtered rating recovery harness
						let teardownMounted = $state(true);
						let teardownRadioVal = $state<string | null>('discover');
						let teardownTabVal = $state('all');
						let teardownToggleVal = $state('read');
						let removeReadOpen = $state(false);
						let removeReadTarget = $state('discover');

						let sliceFilter = $state<'all' | 'rated' | 'unrated'>('unrated');
						let sliceFailNext = $state(false);
						let sliceSaveDelayMs = $state(0);
						let sliceServerItems = $state<Array<{ id: number; title: string; rating: number | null }>>([
							{ id: 31, title: 'First Unrated', rating: null },
							{ id: 32, title: 'Second Unrated', rating: null },
						]);
						let sliceRoot = $state<HTMLDivElement | null>(null);
						let sliceOverrides = $state<Record<number, number | null>>({});
						const sliceDoc = {
							get activeElement() {
								return document.activeElement;
							},
							get body() {
								return document.body;
							},
							querySelector: (selector: string) => sliceRoot?.querySelector<HTMLElement>(selector) ?? null,
							querySelectorAll: (selector: string) =>
								sliceRoot ? sliceRoot.querySelectorAll<HTMLElement>(selector) : [],
						};
						const sliceController = createReadingHistoryRatingController({
							doc: sliceDoc,
							saveRating: async (id, nextRating) => {
								if (sliceSaveDelayMs > 0) {
									await new Promise((r) => setTimeout(r, sliceSaveDelayMs));
								}
								if (sliceFailNext) {
									throw new Error('Slice save failed');
								}
								sliceServerItems = sliceServerItems.map((entry) =>
									entry.id === id ? { ...entry, rating: nextRating } : entry,
								);
								return nextRating;
							},
							onStateChange: (state) => {
								sliceOverrides = state.overrides;
							},
							afterDomUpdate: () => tick(),
						});
						const visibleSliceItems = $derived(
							sliceServerItems
								.map((entry) => ({
									...entry,
									rating: effectiveBookRating(entry.id, entry.rating, sliceOverrides),
								}))
								.filter((entry) => {
									if (sliceFilter === 'rated') return entry.rating !== null && entry.rating > 0;
									if (sliceFilter === 'unrated') return entry.rating === null || entry.rating <= 0;
									return true;
								}),
						);
					</script>

					<button id="before-controls" type="button">Before</button>

					<div id="fractional-host">
						<StarRating
							value={fractionalRating}
							label="Rating for Piranesi"
							busy={ratingBusy}
							groupKey="history-10"
							onchange={(next) => {
								fractionalRating = next;
								commitLog.push(next);
							}}
						/>
					</div>

					<div id="unrated-host">
						<StarRating
							value={unratedRating}
							label="Rating for Station Eleven"
							groupKey="history-11"
							onchange={(next) => {
								unratedRating = next;
							}}
						/>
					</div>

					<div id="imported-host">
						<StarRating
							value={importedItem.rating}
							label="Rating for Imported Decimal Book"
							groupKey="history-22"
							onchange={(next, trigger, clearedViaButton) => {
								void historyController.update(importedItem, next, 'history', trigger, clearedViaButton);
							}}
						/>
						<output id="imported-state">
							{String(importedItem.rating)}|{savedHistoryPayloads.map((v) => String(v)).join(',')}
						</output>
					</div>
					<button id="toggle-fail-save" type="button" onclick={() => (shouldFailSave = !shouldFailSave)}>
						Toggle fail save
					</button>
					<button id="reset-imported-333" type="button" onclick={() => {
						serverImportedRating = 3.33;
						historyController.reconcileServerHistory();
						savedHistoryPayloads = [];
					}}>
						Reset imported 3.33
					</button>

					<button id="open-mark-read" type="button" onclick={openMarkRead}>
						Mark Read
					</button>
					<output id="mark-read-state">
						{String(markReadOpen)}|{String(markReadRating)}|{submittedNewRatings.join(';')}
					</output>
					<ModalDialog
						open={markReadOpen}
						ariaLabelledby="mark-read-title"
						onClose={closeMarkRead}
					>
						<h2 id="mark-read-title">Finished reading?</h2>
						<button id="close-mark-read-x" type="button" data-modal-initial-focus onclick={closeMarkRead}>
							Close Mark Read dialog
						</button>
						<form id="mark-read-form" onsubmit={submitMarkReadForm}>
							<input id="mark-read-hidden-rating" type="hidden" name="rating" value={markReadRating || ''} />
							<p id="mark-read-rating-label">How did it stay with you?</p>
							<div id="mark-read-star-host">
								<StarRating bind:value={markReadRating} labelledBy="mark-read-rating-label" />
							</div>
							<button id="cancel-mark-read-not-yet" type="button" onclick={closeMarkRead}>Not yet</button>
							<button id="submit-mark-read" type="submit">Submit Mark Read</button>
						</form>
					</ModalDialog>

					<button id="toggle-busy" type="button" onclick={() => (ratingBusy = !ratingBusy)}>
						Toggle busy
					</button>
					<button id="reset-45" type="button" onclick={() => (fractionalRating = 4.5)}>
						Reset 4.5
					</button>

					<div id="picker-host">
						<ThemePicker compact={false} />
					</div>

					<button id="after-controls" type="button">After</button>
					<output id="commit-log">{String(fractionalRating)}|{commitLog.map((v) => String(v)).join(',')}</output>

					<div id="teardown-controls">
						<button id="toggle-teardown" type="button" onclick={() => (teardownMounted = !teardownMounted)}>
							Toggle teardown
						</button>
						<button id="open-remove-read" type="button" onclick={() => (removeReadOpen = true)}>
							Open remove read
						</button>
						{#if teardownMounted}
							<div id="teardown-radio-host">
								<RadioGroup
									label="Teardown destination"
									items={[
										{ value: 'discover', label: 'Return to Discover' },
										{ value: 'shortlist', label: 'Move to Shortlist' },
									]}
									bind:value={teardownRadioVal}
								/>
							</div>
							<div id="teardown-star-host">
								<StarRating value={4} label="Teardown rating" groupKey="teardown-40" />
							</div>
							<div id="teardown-tabs-host">
								<SegmentedTabs
									ariaLabel="Teardown tabs"
									idPrefix="teardown-tab"
									tabs={[
										{ value: 'all', label: 'All' },
										{ value: 'permanent', label: 'Permanent' },
									]}
									bind:value={teardownTabVal}
								/>
							</div>
							<div id="teardown-toggle-host">
								<ToggleButtonGroup
									ariaLabel="Teardown toggles"
									options={[
										{ value: 'all', label: 'All' },
										{ value: 'read', label: 'Read' },
									]}
									bind:value={teardownToggleVal}
								/>
							</div>
						{/if}
						{#if removeReadOpen}
							<ModalDialog
								open={removeReadOpen}
								ariaLabelledby="teardown-remove-title"
								onClose={() => (removeReadOpen = false)}
							>
								<h2 id="teardown-remove-title">Remove from read</h2>
								<RadioGroup
									labelledBy="teardown-remove-title"
									items={[
										{ value: 'discover', label: 'Return to Discover' },
										{ value: 'shortlist', label: 'Move to Shortlist' },
									]}
									bind:value={removeReadTarget}
								>
									{#snippet item(entry, state)}
										<button
											type="button"
											role="radio"
											aria-checked={state.checked}
											tabindex={state.tabIndex}
											data-teardown-remove-radio={entry.value}
											data-modal-initial-focus={state.checked ? '' : undefined}
											onclick={state.select}
										>
											{entry.label}
										</button>
									{/snippet}
								</RadioGroup>
							</ModalDialog>
						{/if}
					</div>

					<div id="slice-recovery-host" bind:this={sliceRoot}>
						<label for="reading-history-rating-filter">Rating</label>
						<select id="reading-history-rating-filter" bind:value={sliceFilter}>
							<option value="all">Any rating</option>
							<option value="rated">Rated</option>
							<option value="unrated">Unrated</option>
						</select>
						<button id="slice-fail-on" type="button" onclick={() => (sliceFailNext = true)}>Fail next</button>
						<button id="slice-fail-off" type="button" onclick={() => (sliceFailNext = false)}>Allow next</button>
						<button id="slice-delay-40" type="button" onclick={() => (sliceSaveDelayMs = 40)}>Delay 40</button>
						<button id="slice-delay-0" type="button" onclick={() => (sliceSaveDelayMs = 0)}>Delay 0</button>
						{#each visibleSliceItems as entry (entry.id)}
							<div data-slice-card={entry.id}>
								<StarRating
									value={entry.rating}
									label={'Rating for ' + entry.title}
									groupKey={'history-' + entry.id}
									onchange={(next, trigger, clearedViaButton) => {
										void sliceController.update(entry, next, 'history', trigger, clearedViaButton);
									}}
								/>
							</div>
						{/each}
					</div>
				`,
				'src/lib/components/__virtual_radiogroup_entry.ts': `
					import { flushSync, mount } from 'svelte';
					import RadioHost from './__virtual_RadioHost.svelte';

					const runtimeErrors: string[] = [];
					window.addEventListener('error', (event) => {
						runtimeErrors.push(String(event.error?.message ?? event.message ?? event.error));
					});
					window.addEventListener('unhandledrejection', (event) => {
						runtimeErrors.push(
							event.reason instanceof Error ? event.reason.message : String(event.reason),
						);
					});

					mount(RadioHost, { target: document.getElementById('app')! });
					Object.assign(window, {
						__flush: flushSync,
						__runtimeErrors: runtimeErrors,
					});
				`,
			},
		});
		session = await CdpBrowserSession.launch();
		await session.loadBundle(bundle);
	}, 30_000);

	afterAll(async () => {
		await session?.close();
	});

	it('exposes busy state and fractional description on role="radiogroup" in Chromium AXTree, saves whole integers on fractional reselect, and restores tabindex="0" on focusout across StarRating and ThemePicker', async () => {
		// 1. Fractional 4.5 rating exposes checked star 5, description on radiogroup, and Clear rating
		const initialGroupAx = await session.getAxSummary('#fractional-host [role="radiogroup"]');
		expect(initialGroupAx.role).toBe('radiogroup');
		expect(initialGroupAx.name).toBe('Rating for Piranesi');
		expect(initialGroupAx.description).toContain('4.5');

		const starFiveAx = await session.getAxSummary('[data-rating-star="history-10-5"]');
		expect(starFiveAx.checked).toBe('true');

		// 2. Busy state is exposed on role="radiogroup" in Accessibility.getFullAXTree
		const readBusyFromFullAxTree = async () => {
			const tree = (await session.send('Accessibility.getFullAXTree')) as {
				nodes?: Array<{
					role?: { value?: string };
					name?: { value?: string };
					properties?: Array<{ name?: string; value?: { value?: unknown } }>;
				}>;
			};
			const node = (tree.nodes ?? []).find(
				(entry) =>
					entry.role?.value === 'radiogroup' && entry.name?.value === 'Rating for Piranesi',
			);
			return Boolean(node?.properties?.find((prop) => prop.name === 'busy')?.value?.value);
		};

		expect(await readBusyFromFullAxTree()).toBe(false);

		await session.evaluate(`
			(() => {
				document.getElementById('toggle-busy').click();
				window.__flush();
			})()
		`);
		expect(await readBusyFromFullAxTree()).toBe(true);

		await session.evaluate(`
			(() => {
				document.getElementById('toggle-busy').click();
				window.__flush();
			})()
		`);
		expect(await readBusyFromFullAxTree()).toBe(false);

		// 3. Selecting star 5 on a 4.5 fractional rating commits whole integer 5 instead of clearing, and Backspace clears
		const fractionalEdits = await session.evaluate<{
			afterClickFive: string;
			hasFractionalDescAfterFive: boolean;
			afterClickFour: string;
			afterBackspace: string;
			hasClearAfterBackspace: boolean;
		}>(`
			(() => {
				const star5 = document.querySelector('[data-rating-star="history-10-5"]');
				star5.click();
				window.__flush();
				const afterClickFive = document.getElementById('commit-log').textContent ?? '';
				const hasFractionalDescAfterFive = Boolean(
					document.querySelector('#fractional-host [role="radiogroup"]')?.hasAttribute('aria-describedby'),
				);

				document.getElementById('reset-45').click();
				window.__flush();
				const star4 = document.querySelector('[data-rating-star="history-10-4"]');
				star4.click();
				window.__flush();
				const afterClickFour = document.getElementById('commit-log').textContent ?? '';

				document.getElementById('reset-45').click();
				window.__flush();
				const activeStar5 = document.querySelector('[data-rating-star="history-10-5"]');
				activeStar5.focus();
				activeStar5.dispatchEvent(new KeyboardEvent('keydown', { key: 'Backspace', bubbles: true, cancelable: true }));
				window.__flush();
				const afterBackspace = document.getElementById('commit-log').textContent ?? '';
				const hasClearAfterBackspace = Boolean(document.querySelector('[data-rating-clear="history-10"]'));

				return {
					afterClickFive,
					hasFractionalDescAfterFive,
					afterClickFour,
					afterBackspace,
					hasClearAfterBackspace,
				};
			})()
		`);
		expect(fractionalEdits).toEqual({
			afterClickFive: '5|5',
			hasFractionalDescAfterFive: false,
			afterClickFour: '4|5,4',
			afterBackspace: 'null|5,4,null',
			hasClearAfterBackspace: false,
		});

		// 4. Arrow movement + focusout restores tabindex="0" across rated StarRating, unrated StarRating, and ThemePicker
		const focusRecovery = await session.evaluate<{
			ratedDuringArrow: string[];
			ratedAfterFocusOut: string[];
			unratedDuringArrow: string[];
			unratedAfterFocusOut: string[];
			modeCheckedIdx: number;
			modeDuringArrow: number;
			modeAfterFocusOut: number;
			themeDuringArrow: number;
			themeAfterFocusOut: number;
			uncheckedZeroTabStops: number;
		}>(`
			(() => {
				// Set Piranesi to whole 4 stars so star 4 (index 3) is checked
				document.querySelector('[data-rating-star="history-10-4"]').click();
				window.__flush();

				const getTabIndices = (selector) =>
					Array.from(document.querySelectorAll(selector)).map((el) => el.getAttribute('tabindex') ?? '');

				// Rated StarRating: arrow from star 4 -> star 2, then focusout to Clear rating button
				const star4 = document.querySelector('[data-rating-star="history-10-4"]');
				star4.focus();
				star4.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true, cancelable: true }));
				document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true, cancelable: true }));
				window.__flush();
				const ratedDuringArrow = getTabIndices('#fractional-host [role="radio"]');

				document.querySelector('[data-rating-clear="history-10"]').focus();
				window.__flush();
				const ratedAfterFocusOut = getTabIndices('#fractional-host [role="radio"]');

				// Unrated StarRating: arrow from star 1 -> star 3, then focusout to toggle-busy
				const unratedStar1 = document.querySelector('[data-rating-star="history-11-1"]');
				unratedStar1.focus();
				unratedStar1.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true }));
				document.activeElement.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true }));
				window.__flush();
				const unratedDuringArrow = getTabIndices('#unrated-host [role="radio"]');

				document.getElementById('toggle-busy').focus();
				window.__flush();
				const unratedAfterFocusOut = getTabIndices('#unrated-host [role="radio"]');

				// Open ThemePicker and test Color mode + 24-palette Theme radiogroups
				document.querySelector('#picker-host button[aria-label="Choose appearance"]').click();
				window.__flush();

				const pickerGroups = document.querySelectorAll('#picker-host [role="radiogroup"]');
				const modeRadios = Array.from(pickerGroups[0].querySelectorAll('[role="radio"]'));
				const themeRadios = Array.from(pickerGroups[1].querySelectorAll('[role="radio"]'));
				const modeCheckedIdx = modeRadios.findIndex((el) => el.getAttribute('aria-checked') === 'true');
				const checkedThemeIdx = themeRadios.findIndex((el) => el.getAttribute('aria-checked') === 'true');

				modeRadios[modeCheckedIdx].focus();
				modeRadios[modeCheckedIdx].dispatchEvent(
					new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true }),
				);
				window.__flush();
				const modeDuringArrow = modeRadios.findIndex((el) => el.getAttribute('tabindex') === '0');

				// Tabbing from Color mode into Theme radiogroup resets Color mode tabindex="0" to checked mode
				themeRadios[checkedThemeIdx].focus();
				window.__flush();
				const modeAfterFocusOut = modeRadios.findIndex((el) => el.getAttribute('tabindex') === '0');

				// Arrow down in 24-palette Theme grid, then focusout to Close button
				themeRadios[checkedThemeIdx].dispatchEvent(
					new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true, cancelable: true }),
				);
				window.__flush();
				const themeDuringArrow = themeRadios.findIndex((el) => el.getAttribute('tabindex') === '0');

				document.querySelector('#picker-host button[aria-label="Close appearance picker"]').focus();
				window.__flush();
				const themeAfterFocusOut = themeRadios.findIndex((el) => el.getAttribute('tabindex') === '0');

				// Zero rated/selected radiogroups leave tabindex="0" on an unchecked radio
				const uncheckedZeroTabStops = [pickerGroups[0], pickerGroups[1], document.querySelector('#fractional-host [role="radiogroup"]')].filter(
					(group) => {
						const zeroStop = group.querySelector('[role="radio"][tabindex="0"]');
						return zeroStop?.getAttribute('aria-checked') !== 'true';
					},
				).length;

				return {
					ratedDuringArrow,
					ratedAfterFocusOut,
					unratedDuringArrow,
					unratedAfterFocusOut,
					modeCheckedIdx,
					modeDuringArrow,
					modeAfterFocusOut,
					themeDuringArrow,
					themeAfterFocusOut,
					uncheckedZeroTabStops,
				};
			})()
		`);

		expect(focusRecovery.ratedDuringArrow).toEqual(['-1', '0', '-1', '-1', '-1']);
		expect(focusRecovery.ratedAfterFocusOut).toEqual(['-1', '-1', '-1', '0', '-1']);
		expect(focusRecovery.unratedDuringArrow).toEqual(['-1', '-1', '0', '-1', '-1']);
		expect(focusRecovery.unratedAfterFocusOut).toEqual(['0', '-1', '-1', '-1', '-1']);
		expect(focusRecovery.modeDuringArrow).not.toBe(focusRecovery.modeCheckedIdx);
		expect(focusRecovery.modeAfterFocusOut).toBe(focusRecovery.modeCheckedIdx);
		expect(focusRecovery.themeDuringArrow).not.toBe(focusRecovery.themeAfterFocusOut);
		expect(focusRecovery.uncheckedZeroTabStops).toBe(0);
	});

	it('verifies clear, quarter-star select, failed-save rollback, and cancel behavior across existing reads (including lossless 3.33 imports) and new Mark Read flows', async () => {
		// 1. Existing read with arbitrary imported 3.33 renders losslessly, rolls back to 3.33 on failed clear,
		//    clears via Clear rating button (moving focus to star 1), sets 3.75 via select, and clears via select Unrated
		const existingReadFlow = await session.evaluate<{
			initialState: string;
			initialSelectValue: string;
			initialPartialFill: string | null;
			afterFailedClear: string;
			afterButtonClear: string;
			focusedAfterButtonClear: string | null;
			afterSelectQuarter: string;
			afterSelectUnrated: string;
		}>(`
			(async () => {
				document.getElementById('reset-imported-333').click();
				window.__flush();

				const initialState = document.getElementById('imported-state').textContent?.trim() ?? '';
				const select = document.querySelector('[data-rating-select="history-22"]');
				const initialSelectValue = select.value;
				const initialPartialFill = document.querySelector('[data-rating-star="history-22-4"]')?.getAttribute('data-fill') ?? null;

				// Simulate failed save when clearing -> controller rolls back to exact 3.33
				document.getElementById('toggle-fail-save').click();
				window.__flush();
				document.querySelector('[data-rating-clear="history-22"]').click();
				await new Promise((r) => setTimeout(r, 20));
				window.__flush();
				const afterFailedClear = document.getElementById('imported-state').textContent?.trim() ?? '';

				// Re-enable save and clear via Clear rating button -> commits null and focuses star 1
				document.getElementById('toggle-fail-save').click();
				window.__flush();
				const clearBtn = document.querySelector('[data-rating-clear="history-22"]');
				clearBtn.focus();
				clearBtn.click();
				await new Promise((r) => setTimeout(r, 20));
				window.__flush();
				const afterButtonClear = document.getElementById('imported-state').textContent?.trim() ?? '';
				const focusedAfterButtonClear = document.activeElement?.getAttribute('data-rating-star') ?? null;

				// Set 3.75 via quarter-star <select>
				select.value = '3.75';
				select.dispatchEvent(new Event('change', { bubbles: true }));
				await new Promise((r) => setTimeout(r, 20));
				window.__flush();
				const afterSelectQuarter = document.getElementById('imported-state').textContent?.trim() ?? '';

				// Clear back to Unrated via <select> ""
				select.value = '';
				select.dispatchEvent(new Event('change', { bubbles: true }));
				await new Promise((r) => setTimeout(r, 20));
				window.__flush();
				const afterSelectUnrated = document.getElementById('imported-state').textContent?.trim() ?? '';

				return {
					initialState,
					initialSelectValue,
					initialPartialFill,
					afterFailedClear,
					afterButtonClear,
					focusedAfterButtonClear,
					afterSelectQuarter,
					afterSelectUnrated,
				};
			})()
		`);

		expect(existingReadFlow).toEqual({
			initialState: '3.33|',
			initialSelectValue: '3.33',
			initialPartialFill: '33',
			afterFailedClear: '3.33|',
			afterButtonClear: 'null|null',
			focusedAfterButtonClear: 'history-22-1',
			afterSelectQuarter: '3.75|null,3.75',
			afterSelectUnrated: 'null|null,3.75,null',
		});

		// 2. New read (Mark Read modal): select 4.25 -> clear via Clear rating / select Unrated -> submit unrated ("");
		//    select 3.75 -> cancel via "Not yet", close X, and real CDP Escape without submitting or leaking state on reopen
		const newReadPreEscape = await session.evaluate<{
			initialModalRating: string;
			initialHiddenValue: string;
			hasInitialClear: boolean;
			afterSelect425Hidden: string;
			afterButtonClearHidden: string;
			afterButtonClearState: string;
			afterSelect025Hidden: string;
			afterSelectUnratedHidden: string;
			afterUnratedSubmitState: string;
			afterCancelNotYetState: string;
			reopenedAfterNotYetHidden: string;
			afterCancelCloseXState: string;
			beforeEscapeState: string;
		}>(`
			(() => {
				document.getElementById('open-mark-read').click();
				window.__flush();

				const getHidden = () => document.getElementById('mark-read-hidden-rating')?.value ?? 'MISSING';
				const getModalSelect = () => document.querySelector('#mark-read-star-host select');
				const getModalClear = () => document.querySelector('#mark-read-star-host .star-rating-clear');

				const initialModalRating = document.getElementById('mark-read-state').textContent?.trim() ?? '';
				const initialHiddenValue = getHidden();
				const hasInitialClear = Boolean(getModalClear());

				// Pick 4.25 via quarter-star select in Mark Read
				const modalSelect = getModalSelect();
				modalSelect.value = '4.25';
				modalSelect.dispatchEvent(new Event('change', { bubbles: true }));
				window.__flush();
				const afterSelect425Hidden = getHidden();

				// Clear via Clear rating button -> resets markReadRating to 0 and hidden input to ""
				getModalClear().click();
				window.__flush();
				const afterButtonClearHidden = getHidden();
				const afterButtonClearState = document.getElementById('mark-read-state').textContent?.trim() ?? '';

				// Pick 0.25 via select, then clear via select Unrated (""), then submit unrated read
				modalSelect.value = '0.25';
				modalSelect.dispatchEvent(new Event('change', { bubbles: true }));
				window.__flush();
				const afterSelect025Hidden = getHidden();

				modalSelect.value = '';
				modalSelect.dispatchEvent(new Event('change', { bubbles: true }));
				window.__flush();
				const afterSelectUnratedHidden = getHidden();

				document.getElementById('submit-mark-read').click();
				window.__flush();
				const afterUnratedSubmitState = document.getElementById('mark-read-state').textContent?.trim() ?? '';

				// Reopen, pick 3.75, cancel via "Not yet" -> no submission, reopening starts clean at ""
				document.getElementById('open-mark-read').click();
				window.__flush();
				getModalSelect().value = '3.75';
				getModalSelect().dispatchEvent(new Event('change', { bubbles: true }));
				window.__flush();
				document.getElementById('cancel-mark-read-not-yet').click();
				window.__flush();
				const afterCancelNotYetState = document.getElementById('mark-read-state').textContent?.trim() ?? '';

				// Reopen after cancel -> clean unrated state, pick 2 via star radio, cancel via Close X
				document.getElementById('open-mark-read').click();
				window.__flush();
				const reopenedAfterNotYetHidden = getHidden();
				document.querySelector('#mark-read-star-host [aria-label="2 stars"]').click();
				window.__flush();
				document.getElementById('close-mark-read-x').click();
				window.__flush();
				const afterCancelCloseXState = document.getElementById('mark-read-state').textContent?.trim() ?? '';

				// Reopen and pick 4.75 before dispatching real browser Escape key
				document.getElementById('open-mark-read').click();
				window.__flush();
				getModalSelect().value = '4.75';
				getModalSelect().dispatchEvent(new Event('change', { bubbles: true }));
				window.__flush();
				const beforeEscapeState = document.getElementById('mark-read-state').textContent?.trim() ?? '';

				return {
					initialModalRating,
					initialHiddenValue,
					hasInitialClear,
					afterSelect425Hidden,
					afterButtonClearHidden,
					afterButtonClearState,
					afterSelect025Hidden,
					afterSelectUnratedHidden,
					afterUnratedSubmitState,
					afterCancelNotYetState,
					reopenedAfterNotYetHidden,
					afterCancelCloseXState,
					beforeEscapeState,
				};
			})()
		`);

		expect(newReadPreEscape).toEqual({
			initialModalRating: 'true|0|',
			initialHiddenValue: '',
			hasInitialClear: false,
			afterSelect425Hidden: '4.25',
			afterButtonClearHidden: '',
			afterButtonClearState: 'true|0|',
			afterSelect025Hidden: '0.25',
			afterSelectUnratedHidden: '',
			afterUnratedSubmitState: 'false|0|',
			afterCancelNotYetState: 'false|0|',
			reopenedAfterNotYetHidden: '',
			afterCancelCloseXState: 'false|0|',
			beforeEscapeState: 'true|4.75|',
		});

		await session.send('Input.dispatchKeyEvent', {
			type: 'rawKeyDown',
			key: 'Escape',
			code: 'Escape',
			windowsVirtualKeyCode: 27,
			nativeVirtualKeyCode: 27,
		});
		await session.send('Input.dispatchKeyEvent', {
			type: 'keyUp',
			key: 'Escape',
			code: 'Escape',
			windowsVirtualKeyCode: 27,
			nativeVirtualKeyCode: 27,
		});

		const newReadPostEscape = await session.evaluate<{
			afterCancelEscapeState: string;
			reopenedAfterEscapeHidden: string;
			afterRatedSubmitState: string;
		}>(`
			(() => {
				window.__flush();
				const afterCancelEscapeState = document.getElementById('mark-read-state').textContent?.trim() ?? '';

				// Reopen one final time -> starts clean at "", pick 4.25, and submit rated Mark Read
				document.getElementById('open-mark-read').click();
				window.__flush();
				const reopenedAfterEscapeHidden = document.getElementById('mark-read-hidden-rating')?.value ?? 'MISSING';
				const modalSelect = document.querySelector('#mark-read-star-host select');
				modalSelect.value = '4.25';
				modalSelect.dispatchEvent(new Event('change', { bubbles: true }));
				window.__flush();
				document.getElementById('submit-mark-read').click();
				window.__flush();
				const afterRatedSubmitState = document.getElementById('mark-read-state').textContent?.trim() ?? '';

				return {
					afterCancelEscapeState,
					reopenedAfterEscapeHidden,
					afterRatedSubmitState,
				};
			})()
		`);

		expect(newReadPostEscape).toEqual({
			afterCancelEscapeState: 'false|0|',
			reopenedAfterEscapeHidden: '',
			afterRatedSubmitState: 'false|0|;4.25',
		});
	});

	it('unmounts focused rovingFocus primitives and Escape modals without Svelte 5 state_unsafe_mutation errors, and recovers focus on virtual-cursor clicks and save rollbacks', async () => {
		await session.evaluate(`window.__runtimeErrors.length = 0`);

		// 1. Unmount focused RadioGroup, StarRating, SegmentedTabs, and ToggleButtonGroup via Svelte 5 {#if} teardown
		for (const focusSelector of [
			'#teardown-radio-host [role="radio"][tabindex="0"]',
			'#teardown-star-host [role="radio"][tabindex="0"]',
			'#teardown-tabs-host [role="tab"][tabindex="0"]',
			'#teardown-toggle-host button[tabindex="0"]',
		]) {
			const errorsAfterCycle = await session.evaluate<string[]>(`
				(() => {
					const target = document.querySelector(${JSON.stringify(focusSelector)});
					target.focus();
					document.getElementById('toggle-teardown').click();
					window.__flush();
					document.getElementById('toggle-teardown').click();
					window.__flush();
					return [...window.__runtimeErrors];
				})()
			`);
			expect(errorsAfterCycle, `unexpected error unmounting ${focusSelector}`).toEqual([]);
		}

		// 2. Open RemoveRead-style {#if} ModalDialog with data-modal-initial-focus on checked radio, and MarkRead dialog with focused StarRating, then close each via real Escape key
		const focusedRemoveRadio = await session.evaluate<string | null>(`
			(() => {
				document.getElementById('open-remove-read').focus();
				document.getElementById('open-remove-read').click();
				window.__flush();
				return document.activeElement?.getAttribute('data-teardown-remove-radio') ?? null;
			})()
		`);
		expect(focusedRemoveRadio).toBe('discover');

		await session.send('Input.dispatchKeyEvent', {
			type: 'rawKeyDown',
			key: 'Escape',
			code: 'Escape',
			windowsVirtualKeyCode: 27,
			nativeVirtualKeyCode: 27,
		});
		await session.send('Input.dispatchKeyEvent', {
			type: 'keyUp',
			key: 'Escape',
			code: 'Escape',
			windowsVirtualKeyCode: 27,
			nativeVirtualKeyCode: 27,
		});

		const afterRemoveEscape = await session.evaluate<{
			errors: string[];
			restoredId: string | null;
		}>(`
			(() => {
				window.__flush();
				document.getElementById('open-mark-read').focus();
				document.getElementById('open-mark-read').click();
				window.__flush();
				document.querySelector('#mark-read-star-host [role="radio"][tabindex="0"]').focus();
				return {
					errors: [...window.__runtimeErrors],
					restoredId: 'open-remove-read',
				};
			})()
		`);
		expect(afterRemoveEscape.errors).toEqual([]);

		await session.send('Input.dispatchKeyEvent', {
			type: 'rawKeyDown',
			key: 'Escape',
			code: 'Escape',
			windowsVirtualKeyCode: 27,
			nativeVirtualKeyCode: 27,
		});
		await session.send('Input.dispatchKeyEvent', {
			type: 'keyUp',
			key: 'Escape',
			code: 'Escape',
			windowsVirtualKeyCode: 27,
			nativeVirtualKeyCode: 27,
		});

		const afterMarkReadEscapeErrors = await session.evaluate<string[]>(`
			(() => {
				window.__flush();
				return [...window.__runtimeErrors];
			})()
		`);
		expect(afterMarkReadEscapeErrors).toEqual([]);

		// 3. Virtual-cursor click (star 1 focused while star 4 .click() fires) on filtered "unrated" slice recovers focus to next card, then to #reading-history-rating-filter when slice empties
		const virtualCursorOutcome = await session.evaluate<{
			focusedAfterFirstCard: string | null;
			focusedAfterLastCard: string | null;
			errors: string[];
		}>(`
			(async () => {
				const star31One = document.querySelector('[data-rating-star="history-31-1"]');
				const star31Four = document.querySelector('[data-rating-star="history-31-4"]');
				star31One.focus();
				star31Four.click();
				window.__flush();
				await new Promise((r) => setTimeout(r, 20));
				window.__flush();
				const focusedAfterFirstCard = document.activeElement?.getAttribute('data-rating-star') ?? null;

				const star32Five = document.querySelector('[data-rating-star="history-32-5"]');
				star32Five.click();
				window.__flush();
				await new Promise((r) => setTimeout(r, 20));
				window.__flush();
				const focusedAfterLastCard = document.activeElement?.id ?? null;

				return {
					focusedAfterFirstCard,
					focusedAfterLastCard,
					errors: [...window.__runtimeErrors],
				};
			})()
		`);
		expect(virtualCursorOutcome).toEqual({
			focusedAfterFirstCard: 'history-32-1',
			focusedAfterLastCard: 'reading-history-rating-filter',
			errors: [],
		});

		// 4. Failed-save rollback unmount: rate unrated card while on "all", switch to "rated" while PUT is in flight, keep focus on rated star -> rollback unmounts card and moves focus to remaining rated card / filter without errors
		const rollbackUnmountOutcome = await session.evaluate<{
			focusedAfterRollbackToRemaining: string | null;
			focusedAfterRollbackToEmpty: string | null;
			errors: string[];
		}>(`
			(async () => {
				const filterEl = document.getElementById('reading-history-rating-filter');
				filterEl.value = 'all';
				filterEl.dispatchEvent(new Event('change', { bubbles: true }));
				window.__flush();

				// Clear 31 back to null so 31 is unrated and 32 is rated (5)
				document.querySelector('[data-rating-clear="history-31"]').click();
				await new Promise((r) => setTimeout(r, 20));
				window.__flush();

				document.getElementById('slice-fail-on').click();
				document.getElementById('slice-delay-40').click();
				window.__flush();

				// Optimistically rate 31 -> 4 while save will fail after 40ms
				const star31Four = document.querySelector('[data-rating-star="history-31-4"]');
				star31Four.focus();
				star31Four.click();
				window.__flush();

				// Switch filter to "rated" (both 31 and 32 visible) and focus 31's star 4 before rollback settles
				filterEl.value = 'rated';
				filterEl.dispatchEvent(new Event('change', { bubbles: true }));
				window.__flush();
				document.querySelector('[data-rating-star="history-31-4"]').focus();

				await new Promise((r) => setTimeout(r, 70));
				window.__flush();
				const focusedAfterRollbackToRemaining =
					document.activeElement?.getAttribute('data-rating-star') ?? null;

				// Now clear 32 under "all" so both are unrated, then optimistically rate 32 -> 3 with failure so "rated" empties on rollback
				filterEl.value = 'all';
				filterEl.dispatchEvent(new Event('change', { bubbles: true }));
				document.getElementById('slice-fail-off').click();
				document.getElementById('slice-delay-0').click();
				window.__flush();
				document.querySelector('[data-rating-clear="history-32"]').click();
				await new Promise((r) => setTimeout(r, 20));
				window.__flush();

				document.getElementById('slice-fail-on').click();
				document.getElementById('slice-delay-40').click();
				window.__flush();
				const star32Three = document.querySelector('[data-rating-star="history-32-3"]');
				star32Three.focus();
				star32Three.click();
				window.__flush();

				filterEl.value = 'rated';
				filterEl.dispatchEvent(new Event('change', { bubbles: true }));
				window.__flush();
				document.querySelector('[data-rating-star="history-32-3"]').focus();

				await new Promise((r) => setTimeout(r, 70));
				window.__flush();
				const focusedAfterRollbackToEmpty = document.activeElement?.id ?? null;

				document.getElementById('slice-fail-off').click();
				document.getElementById('slice-delay-0').click();
				window.__flush();

				return {
					focusedAfterRollbackToRemaining,
					focusedAfterRollbackToEmpty,
					errors: [...window.__runtimeErrors],
				};
			})()
		`);
		expect(rollbackUnmountOutcome).toEqual({
			focusedAfterRollbackToRemaining: 'history-32-5',
			focusedAfterRollbackToEmpty: 'reading-history-rating-filter',
			errors: [],
		});
	});
});

describe('ThemePicker and +page.svelte ARIA wiring', () => {
	it('replaces stuck aria-pressed grids and sr-only checkbox switches with shared primitives and label/description bindings', () => {
		const themePickerSource = readFileSync(
			fileURLToPath(new URL('./ThemePicker.svelte', import.meta.url)),
			'utf8',
		);
		expect(themePickerSource).not.toContain('aria-pressed');
		expect(themePickerSource).toContain('id="appearance-color-mode-legend"');
		expect(themePickerSource).toContain('labelledBy="appearance-color-mode-legend"');
		expect(themePickerSource).toContain('id="appearance-theme-legend"');
		expect(themePickerSource).toContain('labelledBy="appearance-theme-legend"');
		expect(themePickerSource.match(/<RadioGroup/g)).toHaveLength(2);
		expect(themePickerSource).toContain('border: 2px solid var(--control-border-strong, currentColor)');
		expect(themePickerSource).toContain('strokeWidth={radio.checked ? 2.2 : 1.8}');
		expect(themePickerSource).toContain('forced-color-adjust: none');

		const pickerHtml = render(ThemePicker, { props: { compact: false } }).body;
		const modeSectionMatch = pickerHtml.match(
			/aria-labelledby="appearance-color-mode-legend"[\s\S]*?<\/fieldset>/,
		);
		expect(modeSectionMatch).not.toBeNull();
		const modeHtml = modeSectionMatch![0];
		expect(modeHtml.match(/data-active="true"/g)).toHaveLength(1);
		expect(modeHtml.match(/data-active="false"/g)).toHaveLength(2);
		// Active mode radio renders both mode icon and Check SVG (4 total SVGs across 3 mode buttons: 2 on active + 1 each on 2 inactive)
		expect(modeHtml.match(/<svg\b/g)).toHaveLength(4);
		expect(modeHtml).toContain('stroke-width="2.2"');
		expect(modeHtml).toContain('font-semibold');
		expect(modeHtml).toContain('focus-ring');

		const switchControlAst = collectAstElements(
			parse(
				readFileSync(fileURLToPath(new URL('./SwitchControl.svelte', import.meta.url)), 'utf8'),
				{ modern: true },
			).fragment,
		);
		expect(
			switchControlAst.filter(
				(el) =>
					el.type === 'RegularElement' &&
					el.name === 'button' &&
					getStaticAttr(el, 'role') === 'switch',
			),
		).toHaveLength(1);

		const pageOnlySource = readFileSync(
			fileURLToPath(new URL('../../routes/+page.svelte', import.meta.url)),
			'utf8',
		);
		const readerSubFiles = [
			'./reader/SourcesView.svelte',
			'./reader/SettingsView.svelte',
			'./reader/ReadingHistoryPanel.svelte',
			'./reader/MarkReadModal.svelte',
			'./reader/LibrarrModal.svelte',
		];
		const readerSubSources = readerSubFiles.map((rel) =>
			readFileSync(fileURLToPath(new URL(rel, import.meta.url)), 'utf8'),
		);
		const pageSource = [pageOnlySource, ...readerSubSources].join('\n');
		expect(pageSource).toContain('<ChipToggle');
		expect(pageSource).toContain('id="mark-read-rating-label"');
		expect(pageSource).toContain('labelledBy="mark-read-rating-label"');
		expect(pageSource.match(/<SwitchControl\b/g)).toHaveLength(6);
		expect(pageSource).not.toContain('SwitchField');
		expect(pageSource).not.toMatch(/<input[^>]*role="switch"/);

		const shellElements = collectAstElements(parse(pageOnlySource, { modern: true }).fragment);
		const stickyShell = shellElements.find(
			(el) => getStaticAttr(el, 'data-sticky-shell') !== undefined,
		);
		expect(stickyShell).toBeDefined();
		for (const viewComp of shellElements.filter(
			(el) => el.type === 'Component' && (el.name === 'SourcesView' || el.name === 'SettingsView'),
		)) {
			expect(viewComp.start).toBeGreaterThanOrEqual(stickyShell!.start);
			expect(viewComp.end).toBeLessThanOrEqual(stickyShell!.end);
		}

		const pageElements = [
			...shellElements,
			...readerSubSources.flatMap((src) => collectAstElements(parse(src, { modern: true }).fragment)),
		];
		const switchControls = pageElements.filter(
			(el) => el.type === 'Component' && el.name === 'SwitchControl',
		);
		expect(switchControls).toHaveLength(6);

		const digestSwitches = switchControls.filter((sw) =>
			(getStaticAttr(sw, 'id') ?? '').startsWith('digest-'),
		);
		expect(digestSwitches.map((sw) => getStaticAttr(sw, 'id'))).toEqual([
			'digest-enabled',
			'digest-only-new',
			'digest-discord',
			'digest-email',
		]);

		for (const sw of digestSwitches) {
			const id = getStaticAttr(sw, 'id')!;
			expect(getStaticAttr(sw, 'ariaLabel')).toBeUndefined();
			expect(getStaticAttr(sw, 'ariaLabelledBy')).toBe(`${id}-label`);
			expect(getStaticAttr(sw, 'ariaDescribedBy')).toBe(`${id}-description`);
			expect(
				sw.attributes.some((attr) => attr.type === 'BindDirective' && attr.name === 'checked'),
			).toBe(true);

			const matchingLabel = pageElements.find(
				(el) =>
					el.type === 'RegularElement' &&
					el.name === 'label' &&
					getStaticAttr(el, 'id') === `${id}-label` &&
					getStaticAttr(el, 'for') === id,
			);
			expect(matchingLabel, `missing <label id="${id}-label" for="${id}">`).toBeDefined();

			const matchingDescription = pageElements.find(
				(el) =>
					el.type === 'RegularElement' &&
					el.name === 'p' &&
					getStaticAttr(el, 'id') === `${id}-description`,
			);
			expect(matchingDescription, `missing <p id="${id}-description">`).toBeDefined();
		}

		const ratingFilterSelect = pageElements.find(
			(el) =>
				el.type === 'Component' &&
				el.name === 'LabeledSelect' &&
				getStaticAttr(el, 'id') === 'reading-history-rating-filter',
		);
		expect(ratingFilterSelect).toBeDefined();
		expect(getStaticAttr(ratingFilterSelect!, 'label')).toBe('Rating');
		expect(getStaticAttr(ratingFilterSelect!, 'aria-label')).toBeUndefined();

		const recentReadsHistoryButton = pageElements.find(
			(el) =>
				el.type === 'RegularElement' &&
				el.name === 'button' &&
				getStaticAttr(el, 'id') === 'recent-reads-view-history',
		);
		expect(recentReadsHistoryButton).toBeDefined();
	});
});
