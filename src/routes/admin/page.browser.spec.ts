import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import {
	CdpBrowserSession,
	compileSvelteClientBundle
} from '../../lib/components/svelte-dom-test-harness';

describe('admin link copy StatusRegion announcements', () => {
	let session: CdpBrowserSession;

	beforeAll(async () => {
		const bundle = await compileSvelteClientBundle({
			entryFile: 'src/routes/admin/__virtual_admin_copy_entry.svelte.ts',
			files: {
				'src/routes/admin/__virtual_admin_copy_entry.svelte.ts': `
					import { flushSync, mount } from 'svelte';
					import AdminPage from './+page.svelte';

					const baseData = {
						theme: 'cerberus',
						mode: 'dark',
						themeCss: null,
						themeColor: '#121212',
						user: {
							id: 'admin-1',
							profile_id: 'legacy',
							username: 'owner',
							has_local_username: true,
							display_name: 'Owner Admin',
							role: 'admin',
							must_change_password: false
						},
						current_user_id: 'admin-1',
						accounts: [
							{
								id: 'admin-1',
								profile_id: 'legacy',
								username: 'owner',
								has_local_username: true,
								display_name: 'Owner Admin',
								role: 'admin',
								status: 'active'
							},
							{
								id: 'reader-2',
								profile_id: 'profile-reader-2',
								username: 'maya',
								has_local_username: true,
								display_name: 'Maya Reader',
								role: 'user',
								status: 'active'
							}
						],
						identityBackup: null,
						password_enabled: true
					};

					const props = $state<{ data: typeof baseData; form: Record<string, unknown> | null }>({
						data: baseData,
						form: null
					});

					const target = document.getElementById('app') ?? document.body;
					mount(AdminPage, { target, props });

					(window as unknown as Record<string, unknown>).__setAdminForm = (
						nextForm: Record<string, unknown> | null
					) => {
						props.form = nextForm;
						flushSync();
					};
					(window as unknown as Record<string, unknown>).__flush = () => flushSync();
				`
			}
		});

		session = await CdpBrowserSession.launch({ width: 1280, height: 900 });
		await session.loadBundle(bundle);
	}, 45_000);

	afterAll(async () => {
		await session?.close();
	});

	it('mounts StatusRegion persistently and announces invite, repeated, reset, and failed link copies without moving focus', async () => {
		const initial = await session.evaluate<{
			statusCount: number;
			role: string | null;
			ariaLive: string | null;
			ariaAtomic: string | null;
			textContent: string;
			inMain: boolean;
		}>(`(() => {
			const regions = [...document.querySelectorAll('main > div.sr-only[role="status"]')];
			const region = regions[0];
			return {
				statusCount: regions.length,
				role: region?.getAttribute('role') ?? null,
				ariaLive: region?.getAttribute('aria-live') ?? null,
				ariaAtomic: region?.getAttribute('aria-atomic') ?? null,
				textContent: region?.textContent ?? '',
				inMain: Boolean(region && region.parentElement?.tagName === 'MAIN')
			};
		})()`);

		expect(initial).toEqual({
			statusCount: 1,
			role: 'status',
			ariaLive: 'polite',
			ariaAtomic: 'true',
			textContent: '',
			inMain: true
		});

		const inviteUrl = 'https://bookward.example/setup-password/secret-invite-token-123';
		const resetUrl = 'https://bookward.example/setup-password/secret-reset-token-456';

		const inviteFlow = await session.evaluate<{
			clipboardWrites: string[];
			firstAnnouncement: string;
			firstContainsToken: boolean;
			firstButtonLabel: string;
			focusStayedOnFirstClick: boolean;
			repeatMutations: string[];
			secondAnnouncement: string;
			focusStayedOnSecondClick: boolean;
			sameRegionElement: boolean;
		}>(`(async () => {
			const clipboardWrites = [];
			let shouldFail = false;
			Object.defineProperty(navigator, 'clipboard', {
				configurable: true,
				value: {
					writeText: async (text) => {
						if (shouldFail) throw new Error('clipboard denied');
						clipboardWrites.push(text);
					}
				}
			});
			window.__setClipboardFailure = (flag) => {
				shouldFail = flag;
			};

			const initialRegion = document.querySelector('main > div.sr-only[role="status"]');
			window.__setAdminForm({
				formId: 'create',
				message: 'Profile for maya created. Copy the single-use setup link below.',
				setupLink: {
					url: ${JSON.stringify(inviteUrl)},
					expiresAt: '2026-12-08T18:00:00+00:00',
					purpose: 'invite',
					accountId: 'reader-2',
					username: 'maya',
					isLocalhost: false
				}
			});

			const inviteRegion = document.querySelector('[role="region"][aria-label="Setup link for maya"]');
			const copyButton = inviteRegion?.querySelector('button[type="button"]');
			copyButton.focus();
			copyButton.click();
			await new Promise((r) => setTimeout(r, 30));

			const regionAfterFirst = document.querySelector('main > div.sr-only[role="status"]');
			const firstAnnouncement = regionAfterFirst?.textContent ?? '';
			const firstButtonLabel = (copyButton?.textContent ?? '').trim();
			const focusStayedOnFirstClick = document.activeElement === copyButton;

			const repeatMutations = [];
			const observer = new MutationObserver(() => {
				repeatMutations.push(regionAfterFirst?.textContent ?? '');
			});
			observer.observe(regionAfterFirst, { childList: true, characterData: true, subtree: true });

			copyButton.click();
			await new Promise((r) => setTimeout(r, 30));
			observer.disconnect();

			return {
				clipboardWrites,
				firstAnnouncement,
				firstContainsToken: firstAnnouncement.includes('secret-invite-token-123'),
				firstButtonLabel,
				focusStayedOnFirstClick,
				repeatMutations,
				secondAnnouncement: regionAfterFirst?.textContent ?? '',
				focusStayedOnSecondClick: document.activeElement === copyButton,
				sameRegionElement: initialRegion === regionAfterFirst
			};
		})()`);

		expect(inviteFlow.clipboardWrites).toEqual([inviteUrl, inviteUrl]);
		expect(inviteFlow.firstAnnouncement).toBe('Setup link copied to clipboard.');
		expect(inviteFlow.firstContainsToken).toBe(false);
		expect(inviteFlow.firstButtonLabel).toBe('Copied');
		expect(inviteFlow.focusStayedOnFirstClick).toBe(true);
		expect(inviteFlow.repeatMutations).toEqual(['', 'Setup link copied to clipboard.']);
		expect(inviteFlow.secondAnnouncement).toBe('Setup link copied to clipboard.');
		expect(inviteFlow.focusStayedOnSecondClick).toBe(true);
		expect(inviteFlow.sameRegionElement).toBe(true);

		const resetAndErrorFlow = await session.evaluate<{
			resetAnnouncement: string;
			resetContainsToken: boolean;
			resetButtonLabel: string;
			focusStayedOnResetClick: boolean;
			statusAfterFailure: string;
			alertAfterFailure: string;
		}>(`(async () => {
			const statusRegion = document.querySelector('main > div.sr-only[role="status"]');
			window.__setAdminForm({
				formId: 'generateSetupLink-reader-2',
				message: 'Single-use reset link generated.',
				setupLink: {
					url: ${JSON.stringify(resetUrl)},
					expiresAt: '2026-12-09T18:00:00+00:00',
					purpose: 'reset',
					accountId: 'reader-2',
					username: 'maya',
					isLocalhost: false
				}
			});

			const resetCard = document.querySelector('[role="region"][aria-label="Reset link for Maya Reader"]');
			const copyButton = resetCard?.querySelector('button[type="button"]');
			copyButton.focus();
			copyButton.click();
			await new Promise((r) => setTimeout(r, 30));

			const resetAnnouncement = statusRegion?.textContent ?? '';
			const resetButtonLabel = (copyButton?.textContent ?? '').trim();
			const focusStayedOnResetClick = document.activeElement === copyButton;

			window.__setClipboardFailure(true);
			copyButton.click();
			await new Promise((r) => setTimeout(r, 30));

			const alertText = (resetCard?.querySelector('[role="alert"]')?.textContent ?? '').trim();

			return {
				resetAnnouncement,
				resetContainsToken: resetAnnouncement.includes('secret-reset-token-456'),
				resetButtonLabel,
				focusStayedOnResetClick,
				statusAfterFailure: statusRegion?.textContent ?? '',
				alertAfterFailure: alertText
			};
		})()`);

		expect(resetAndErrorFlow).toEqual({
			resetAnnouncement: 'Reset link copied to clipboard.',
			resetContainsToken: false,
			resetButtonLabel: 'Copied',
			focusStayedOnResetClick: true,
			statusAfterFailure: '',
			alertAfterFailure:
				'Could not copy automatically. Select the link field and copy it manually.'
		});
	});
});
