import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { CdpBrowserSession, compileSvelteClientBundle } from './svelte-dom-test-harness.js';

describe('PopoverDialog transitions in Chromium', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/__virtual_popover_entry.ts',
			files: {
				'src/lib/components/__virtual_PopoverHost.svelte': `
					<script lang="ts">
						import PopoverDialog from './PopoverDialog.svelte';
					</script>
					<PopoverDialog topLayer panelId="panel" triggerLabel="Menu" dialogLabel="Menu">
						{#snippet trigger()}Menu{/snippet}
						{#snippet children()}<button id="inside">Inside</button>{/snippet}
					</PopoverDialog>
				`,
				'src/lib/components/__virtual_popover_entry.ts': `
					import { flushSync, mount } from 'svelte';
					import Host from './__virtual_PopoverHost.svelte';
					mount(Host, { target: document.getElementById('app')! });
					Object.assign(window, {
						__flush: flushSync,
						__wait: (ms: number) => new Promise((r) => setTimeout(r, ms)),
						__trigger: () => document.querySelector('[aria-controls="panel"]'),
						__state: () => {
							const panel = document.getElementById('panel')!;
							return {
								shown: !panel.hidden && panel.matches(':popover-open'),
								inert: panel.inert,
								opacity: Number(getComputedStyle(panel).opacity),
								focus: document.activeElement?.id || document.activeElement?.getAttribute('aria-label'),
							};
						},
					});
				`,
			},
		});
		session = await CdpBrowserSession.launch({ width: 1280, height: 800 }, { forceReducedMotion: false });
		await session.loadBundle(bundle);
	}, 30_000);

	afterAll(async () => {
		await session?.close();
	});

	it('fades in, hands focus back at once on close, then hides when the fade ends', async () => {
		const result = await session.evaluate<Record<string, { opacity: number }>>(`(async () => {
			__trigger().click();
			__flush();
			const opening = __state();
			await __wait(400);
			const open = __state();
			__trigger().click();
			__flush();
			const closing = __state();
			await __wait(400);
			return { opening, open, closing, closed: __state() };
		})()`);
		expect(result.opening.opacity).toBeLessThan(1);
		expect(result).toMatchObject({
			opening: { shown: true, inert: false },
			open: { shown: true, inert: false, opacity: 1, focus: 'inside' },
			closing: { shown: true, inert: true, focus: 'Menu' },
			closed: { shown: false, inert: true },
		});
	});

	it('stays open when reopened mid-fade', async () => {
		const result = await session.evaluate(`(async () => {
			__trigger().click();
			__flush();
			await __wait(400);
			__trigger().click();
			__flush();
			await __wait(40);
			__trigger().click();
			__flush();
			await __wait(400);
			return __state();
		})()`);
		expect(result).toMatchObject({ shown: true, inert: false, opacity: 1, focus: 'inside' });
	});
});
