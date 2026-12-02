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
						import ModalDialog from './ModalDialog.svelte';
						import ThemePicker from './ThemePicker.svelte';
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
