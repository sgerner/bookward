import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { CdpBrowserSession, compileSvelteClientBundle } from './svelte-dom-test-harness.js';

describe('ModalDialog transitions in Chromium', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/lib/components/__virtual_modal_entry.ts',
			files: {
				'src/lib/components/__virtual_ModalHost.svelte': `
					<script lang="ts">
						import ModalDialog from './ModalDialog.svelte';
						let open = $state(false);
						let clicks = $state(0);
					</script>
					<button id="opener" onclick={() => { clicks += 1; open = true; }}>Open {clicks}</button>
					{#if open}
						<ModalDialog open ariaLabel="Test" onClose={() => (open = false)}>
							<p style="width: 300px; height: 200px">Hello</p>
							<button id="close" onclick={() => (open = false)}>Close</button>
						</ModalDialog>
					{/if}
				`,
				'src/lib/components/__virtual_modal_entry.ts': `
					import { flushSync, mount } from 'svelte';
					import Host from './__virtual_ModalHost.svelte';
					mount(Host, { target: document.getElementById('app')! });
					Object.assign(window, {
						__flush: flushSync,
						__wait: (ms: number) => new Promise((r) => setTimeout(r, ms)),
						__state: () => {
							const dialog = document.querySelector('dialog');
							return {
								present: Boolean(dialog),
								modal: Boolean(dialog?.matches(':modal')),
								fading: Boolean(dialog?.matches(':popover-open')) && dialog!.inert,
								focus: document.activeElement?.id ?? '',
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

	it('fades in, releases focus and the page at once on close, then leaves the DOM', async () => {
		const result = await session.evaluate<Record<string, unknown>>(`(async () => {
			const opener = document.getElementById('opener');
			opener.focus();
			opener.click();
			__flush();
			await __wait(40);
			const dialog = document.querySelector('dialog');
			const opacityWhileOpening = Number(getComputedStyle(dialog).opacity);
			await __wait(350);
			const opacityOpen = Number(getComputedStyle(dialog).opacity);
			const opened = __state();
			const widthOpen = dialog.offsetWidth;
			document.getElementById('close').click();
			__flush();
			const closing = __state();
			const widthClosing = dialog.offsetWidth;
			const box = opener.getBoundingClientRect();
			const hit = document.elementFromPoint(box.left + 5, box.top + 5)?.id;
			await __wait(400);
			return { opacityWhileOpening, opacityOpen, opened, closing, sameWidth: widthOpen === widthClosing, hit, closed: __state() };
		})()`);
		expect(result.opacityWhileOpening).toBeLessThan(1);
		expect(result).toMatchObject({
			opacityOpen: 1,
			opened: { present: true, modal: true, fading: false },
			closing: { present: true, modal: false, fading: true, focus: 'opener' },
			sameWidth: true,
			hit: 'opener',
			closed: { present: false, focus: 'opener' },
		});
	});

	it('becomes a working modal again when reopened mid-fade', async () => {
		const result = await session.evaluate<Record<string, unknown>>(`(async () => {
			const opener = document.getElementById('opener');
			opener.click();
			__flush();
			await __wait(300);
			document.getElementById('close').click();
			__flush();
			await __wait(40);
			opener.click();
			__flush();
			await __wait(400);
			const reopened = __state();
			const dialog = document.querySelector('dialog');
			const opacity = Number(getComputedStyle(dialog).opacity);
			const leftovers = dialog.hasAttribute('popover') || dialog.inert || dialog.style.width !== '';
			document.getElementById('close').click();
			__flush();
			const closing = __state();
			await __wait(400);
			return { reopened, opacity, leftovers, closing, closed: __state() };
		})()`);
		expect(result).toMatchObject({
			reopened: { present: true, modal: true, fading: false },
			opacity: 1,
			leftovers: false,
			closing: { modal: false, focus: 'opener' },
			closed: { present: false },
		});
	});
});
