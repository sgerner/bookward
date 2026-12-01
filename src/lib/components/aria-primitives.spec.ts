import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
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

describe('ChipToggle primitive', () => {
	it('renders inactive and active aria-pressed states with matching Skeleton fill classes, shared two-color focus ring, and non-color cues', () => {
		const chipSource = readFileSync(
			fileURLToPath(new URL('./ChipToggle.svelte', import.meta.url)),
			'utf8',
		);
		expect(chipSource).toContain('border: 2px solid var(--control-border-strong, currentColor)');
		expect(chipSource).toContain('var(--focus-ring-outer)');
		expect(chipSource).toContain('border: 2px solid Highlight');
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
		expect(inactive.body).not.toContain('font-semibold');
		expect(inactive.body).not.toContain('<svg');
		expect(inactive.body).not.toContain('preset-filled-secondary-500');
		expect(inactive.body).not.toContain('focus-visible:outline-secondary-500');

		const active = render(ChipToggle, {
			props: {
				pressed: true,
				label: 'Science Fiction',
				ariaLabel: 'Science Fiction filter',
			},
		});
		expect(active.body).toContain('aria-pressed="true"');
		expect(active.body).toContain('data-pressed="true"');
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

describe('ToggleButtonGroup and SegmentedTabs primitives', () => {
	it('renders ToggleButtonGroup with decorative Check icon, semibold active label, 2px border CSS, and Read ( prefix preservation', () => {
		const groupSource = readFileSync(
			fileURLToPath(new URL('./ToggleButtonGroup.svelte', import.meta.url)),
			'utf8',
		);
		expect(groupSource).toContain('border: 2px solid var(--control-border-strong, currentColor)');
		expect(groupSource).toContain('border: 2px solid Highlight');
		expect(groupSource).toContain('#lib/motion.js');
		expect(groupSource).not.toMatch(/function\s+motionDuration\b/);
		expect(groupSource).not.toContain('prefers-reduced-motion');

		const rendered = render(ToggleButtonGroup, {
			props: {
				ariaLabel: 'Filter history',
				value: 'read',
				options: [
					{ value: 'all', label: 'All' },
					{ value: 'maybe_later', label: 'Maybe later' },
					{ value: 'rejected', label: 'Passed' },
					{ value: 'read', label: 'Read (35)' },
				],
			},
		});
		expect(rendered.body).toContain('role="group"');
		expect(rendered.body).toContain('aria-label="Filter history"');
		expect(rendered.body.match(/aria-pressed="true"/g)).toHaveLength(1);
		expect(rendered.body.match(/aria-pressed="false"/g)).toHaveLength(3);
		expect(rendered.body.match(/data-pressed="true"/g)).toHaveLength(1);
		expect(rendered.body.match(/<svg\b/g)).toHaveLength(1);
		expect(rendered.body).toContain('btn-reflow');
		expect(rendered.body).toContain('font-semibold preset-filled-primary-500');

		// Ensure the Read button's textContent (parsed via Svelte AST) starts with "Read (" without duplicate text cues
		const buttons = findElements(parse(rendered.body, { modern: true }).fragment.nodes, 'button');
		expect(buttons).toHaveLength(4);
		const readButtonText = collectText(buttons[3]!.fragment.nodes).trim();
		expect(readButtonText).toBe('Read (35)');
		expect(readButtonText.startsWith('Read (')).toBe(true);
	});

	it('renders SegmentedTabs with single roving tabindex="0", 2px indicator bar, semibold active tab, and opaque counts', () => {
		const tabsSource = readFileSync(
			fileURLToPath(new URL('./SegmentedTabs.svelte', import.meta.url)),
			'utf8',
		);
		expect(tabsSource).not.toContain('opacity-');
		expect(tabsSource).toContain('height: 2px');
		expect(tabsSource).toContain('border: 2px solid var(--control-border-strong, currentColor)');
		expect(tabsSource).toContain('border: 2px solid Highlight');
		expect(tabsSource).toContain('#lib/motion.js');
		expect(tabsSource).not.toMatch(/function\s+motionDuration\b/);
		expect(tabsSource).not.toContain('prefers-reduced-motion');

		const rendered = render(SegmentedTabs, {
			props: {
				ariaLabel: 'Filter sources by lifecycle',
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
		expect(rendered.body).toContain('aria-label="Filter sources by lifecycle"');
		expect(rendered.body.match(/role="tab"/g)).toHaveLength(3);
		expect(rendered.body.match(/aria-selected="true"/g)).toHaveLength(1);
		expect(rendered.body.match(/aria-selected="false"/g)).toHaveLength(2);
		expect(rendered.body.match(/tabindex="0"/g)).toHaveLength(1);
		expect(rendered.body.match(/tabindex="-1"/g)).toHaveLength(2);
		expect(rendered.body).toContain('id="source-tab-permanent"');
		expect(rendered.body).toContain('aria-controls="source-filter-panel"');
		expect(rendered.body.match(/\bsegmented-tab-bar\b/g)).toHaveLength(1);
		expect(rendered.body).not.toContain('opacity-70');
	});
});

describe('Selector primitives real Svelte 5 client DOM and roving focus interactions', () => {
	let selectorSession: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/__virtual_selectors_entry.ts',
			files: {
				'src/lib/components/__virtual_SelectorHost.svelte': `
					<script lang="ts">
						import ChipToggle from './ChipToggle.svelte';
						import SegmentedTabs from './SegmentedTabs.svelte';
						import ToggleButtonGroup from './ToggleButtonGroup.svelte';

						let genrePressed = $state(false);
						let historical = $state(false);
						let sourceTab = $state<'all' | 'permanent' | 'one_time'>('all');
					</script>

					<div id="chip-wrap">
						<ChipToggle
							bind:pressed={genrePressed}
							label="Science Fiction"
							ariaLabel="Science Fiction filter"
						/>
					</div>

					<div id="timing-wrap">
						<ToggleButtonGroup
							ariaLabel="When did you read this book?"
							bind:value={historical}
							options={[
								{ value: false, label: 'Finished recently' },
								{ value: true, label: 'Read in the past' },
							]}
						/>
					</div>

					<div id="tabs-wrap">
						<SegmentedTabs
							ariaLabel="Filter sources by lifecycle"
							idPrefix="source-tab"
							panelId="source-filter-panel"
							bind:value={sourceTab}
							tabs={[
								{ value: 'all', label: 'All', count: 5 },
								{ value: 'permanent', label: 'Permanent', count: 3 },
								{ value: 'one_time', label: 'One-time', count: 2 },
							]}
						/>
					</div>
				`,
				'src/lib/components/__virtual_selectors_entry.ts': `
					import { flushSync, mount } from 'svelte';
					import SelectorHost from './__virtual_SelectorHost.svelte';

					mount(SelectorHost, { target: document.getElementById('app')! });
					(window as unknown as { __flush: typeof flushSync }).__flush = flushSync;
				`,
			},
		});
		selectorSession = await CdpBrowserSession.launch();
		await selectorSession.loadBundle(bundle);
	}, 30_000);

	afterAll(async () => {
		await selectorSession?.close();
	});

	it('updates 2px active borders, decorative checkmarks/bars, roving focus, and clean AXTree names without duplicate labels', async () => {
		const chipInitialAx = await selectorSession.getAxSummary('#chip-wrap button');
		expect(chipInitialAx.name).toBe('Science Fiction filter');

		const chipToggled = await selectorSession.evaluate<{
			idleBorder: string;
			activeBorder: string;
			hasCheckSvg: boolean;
		}>(`
			(() => {
				const btn = document.querySelector('#chip-wrap button');
				const idleBorder = getComputedStyle(btn).borderTopWidth;
				btn.click();
				window.__flush();
				return {
					idleBorder,
					activeBorder: getComputedStyle(btn).borderTopWidth,
					hasCheckSvg: Boolean(btn.querySelector('svg')),
				};
			})()
		`);
		expect(chipToggled).toEqual({
			idleBorder: '1px',
			activeBorder: '2px',
			hasCheckSvg: true,
		});
		const chipActiveAx = await selectorSession.getAxSummary('#chip-wrap button');
		expect(chipActiveAx.name).toBe('Science Fiction filter');

		// Verify ToggleButtonGroup updates aria-pressed, 2px active border, and single-announcement AX name
		const toggleResult = await selectorSession.evaluate<{
			firstPressed: string | null;
			secondPressed: string | null;
			firstBorder: string;
			secondBorder: string;
			svgCount: number;
		}>(`
			(() => {
				const [recentBtn, pastBtn] = document.querySelectorAll('#timing-wrap button');
				pastBtn.click();
				window.__flush();
				return {
					firstPressed: recentBtn.getAttribute('aria-pressed'),
					secondPressed: pastBtn.getAttribute('aria-pressed'),
					firstBorder: getComputedStyle(recentBtn).borderTopWidth,
					secondBorder: getComputedStyle(pastBtn).borderTopWidth,
					svgCount: document.querySelectorAll('#timing-wrap svg').length,
				};
			})()
		`);
		expect(toggleResult).toEqual({
			firstPressed: 'false',
			secondPressed: 'true',
			firstBorder: '1px',
			secondBorder: '2px',
			svgCount: 1,
		});
		const activeTimingAx = await selectorSession.getAxSummary(
			'#timing-wrap button[aria-pressed="true"]',
		);
		expect(activeTimingAx.name).toBe('Read in the past');

		// Verify SegmentedTabs roving focus (ArrowRight, End, Home) updates tabindex, aria-selected, focus, and 2px bar
		const tabNavigation = await selectorSession.evaluate<{
			afterArrowRight: { activeId: string; selectedIds: string[]; tabStops: string[]; barCount: number; activeBorder: string };
			afterEnd: { activeId: string; selectedIds: string[] };
			afterHome: { activeId: string; selectedIds: string[] };
		}>(`
			(() => {
				const tabs = () => Array.from(document.querySelectorAll('#tabs-wrap [role="tab"]'));
				tabs()[0].focus();
				tabs()[0].dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true }));
				window.__flush();
				const afterArrowRight = {
					activeId: document.activeElement?.id ?? '',
					selectedIds: tabs().filter((t) => t.getAttribute('aria-selected') === 'true').map((t) => t.id),
					tabStops: tabs().map((t) => t.getAttribute('tabindex') ?? ''),
					barCount: document.querySelectorAll('#tabs-wrap .segmented-tab-bar').length,
					activeBorder: getComputedStyle(tabs()[1]).borderTopWidth,
				};

				tabs()[1].dispatchEvent(new KeyboardEvent('keydown', { key: 'End', bubbles: true, cancelable: true }));
				window.__flush();
				const afterEnd = {
					activeId: document.activeElement?.id ?? '',
					selectedIds: tabs().filter((t) => t.getAttribute('aria-selected') === 'true').map((t) => t.id),
				};

				tabs()[2].dispatchEvent(new KeyboardEvent('keydown', { key: 'Home', bubbles: true, cancelable: true }));
				window.__flush();
				const afterHome = {
					activeId: document.activeElement?.id ?? '',
					selectedIds: tabs().filter((t) => t.getAttribute('aria-selected') === 'true').map((t) => t.id),
				};

				return { afterArrowRight, afterEnd, afterHome };
			})()
		`);
		expect(tabNavigation).toEqual({
			afterArrowRight: {
				activeId: 'source-tab-permanent',
				selectedIds: ['source-tab-permanent'],
				tabStops: ['-1', '0', '-1'],
				barCount: 1,
				activeBorder: '2px',
			},
			afterEnd: {
				activeId: 'source-tab-one_time',
				selectedIds: ['source-tab-one_time'],
			},
			afterHome: {
				activeId: 'source-tab-all',
				selectedIds: ['source-tab-all'],
			},
		});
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
						import ThemePicker from './ThemePicker.svelte';

						let fractionalRating = $state<number | null>(4.5);
						let unratedRating = $state<number | null>(null);
						let ratingBusy = $state(false);
						let commitLog = $state<Array<number | null>>([]);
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
				`,
				'src/lib/components/__virtual_radiogroup_entry.ts': `
					import { flushSync, mount } from 'svelte';
					import RadioHost from './__virtual_RadioHost.svelte';

					mount(RadioHost, { target: document.getElementById('app')! });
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

		const pageSource = readFileSync(
			fileURLToPath(new URL('../../routes/+page.svelte', import.meta.url)),
			'utf8',
		);
		expect(pageSource).toContain('<ChipToggle');
		expect(pageSource).toContain('id="mark-read-rating-label"');
		expect(pageSource).toContain('labelledBy="mark-read-rating-label"');
		expect(pageSource.match(/<SwitchControl\b/g)).toHaveLength(6);
		expect(pageSource).not.toContain('SwitchField');
		expect(pageSource).not.toMatch(/<input[^>]*role="switch"/);

		const pageElements = collectAstElements(parse(pageSource, { modern: true }).fragment);
		const stickyShell = pageElements.find(
			(el) => getStaticAttr(el, 'data-sticky-shell') !== undefined,
		);
		expect(stickyShell).toBeDefined();

		const switchControls = pageElements.filter(
			(el) => el.type === 'Component' && el.name === 'SwitchControl',
		);
		expect(switchControls).toHaveLength(6);
		for (const sw of switchControls) {
			expect(sw.start).toBeGreaterThanOrEqual(stickyShell!.start);
			expect(sw.end).toBeLessThanOrEqual(stickyShell!.end);
		}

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

	it('blocks raw color-only aria-pressed and tablist selectors in route templates and enforces non-color cues on navigation', () => {
		const routePaths = [
			'../../routes/+page.svelte',
			'../../routes/account/+page.svelte',
			'../../routes/admin/+page.svelte',
			'../../routes/login/+page.svelte',
		];

		for (const relPath of routePaths) {
			const source = readFileSync(fileURLToPath(new URL(relPath, import.meta.url)), 'utf8');
			const elements = collectAstElements(parse(source, { modern: true }).fragment);

			const rawAriaPressedButtons = elements.filter(
				(el) =>
					el.type === 'RegularElement' &&
					el.name === 'button' &&
					el.attributes.some((attr) => attr.type === 'Attribute' && attr.name === 'aria-pressed'),
			);
			expect(
				rawAriaPressedButtons.map((el) => source.slice(el.start, el.end)),
				`${relPath} must use ChipToggle or ToggleButtonGroup instead of raw aria-pressed <button>`,
			).toEqual([]);

			const rawTabsOrTablists = elements.filter(
				(el) =>
					el.type === 'RegularElement' &&
					(getStaticAttr(el, 'role') === 'tablist' || getStaticAttr(el, 'role') === 'tab'),
			);
			expect(
				rawTabsOrTablists.map((el) => source.slice(el.start, el.end)),
				`${relPath} must use SegmentedTabs instead of raw role="tablist" or role="tab" elements`,
			).toEqual([]);
		}

		const pageSource = readFileSync(
			fileURLToPath(new URL('../../routes/+page.svelte', import.meta.url)),
			'utf8',
		);
		const pageElements = collectAstElements(parse(pageSource, { modern: true }).fragment);

		const toggleGroups = pageElements.filter(
			(el) => el.type === 'Component' && el.name === 'ToggleButtonGroup',
		);
		expect(toggleGroups.map((el) => getStaticAttr(el, 'ariaLabel'))).toEqual([
			'Filter history',
			'When did you read this book?',
		]);

		const segmentedTabs = pageElements.filter(
			(el) => el.type === 'Component' && el.name === 'SegmentedTabs',
		);
		expect(segmentedTabs.map((el) => getStaticAttr(el, 'ariaLabel'))).toEqual([
			'Filter sources by lifecycle',
		]);

		for (const navLabel of ['Primary navigation', 'Mobile navigation']) {
			const navEl = pageElements.find(
				(el) =>
					el.type === 'RegularElement' &&
					el.name === 'nav' &&
					getStaticAttr(el, 'aria-label') === navLabel,
			);
			expect(navEl, `missing <nav aria-label="${navLabel}">`).toBeDefined();
			const navSnippet = pageSource.slice(navEl!.start, navEl!.end);
			expect(navSnippet, `${navLabel} missing active strokeWidth 2.2`).toContain('2.2');
			expect(navSnippet, `${navLabel} missing semibold active label`).toContain('font-semibold');
			expect(navSnippet, `${navLabel} missing decorative rounded-full active dot`).toContain(
				'rounded-full',
			);
			expect(navSnippet, `${navLabel} active dot must be aria-hidden`).toContain(
				'aria-hidden="true"',
			);
		}
	});
});
