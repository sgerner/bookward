import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { createRawSnippet } from 'svelte';
import { parse } from 'svelte/compiler';
import { render } from 'svelte/server';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { THEMES } from '#lib/theme.js';
import ChipToggle, { nextChipPressed } from './ChipToggle.svelte';
import RadioGroup, { type RadioItemState } from './RadioGroup.svelte';
import SwitchControl, { nextSwitchChecked } from './SwitchControl.svelte';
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

describe('ChipToggle primitive', () => {
	it('renders inactive and active aria-pressed states with matching Skeleton fill classes and shared two-color focus ring', () => {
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
		expect(inactive.body).toContain('preset-tonal-secondary');
		expect(inactive.body).toContain('focus-ring');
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
		expect(active.body).toContain('preset-filled-secondary-500');
		expect(active.body).toContain('focus-ring');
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
