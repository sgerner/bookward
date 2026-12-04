import { describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import LogoutMenuForm from './LogoutMenuForm.svelte';
import { createLogoutSubmit } from '#lib/reader-form-actions.js';

describe('LogoutMenuForm and createLogoutSubmit', () => {
	it('renders an enhanced POST /auth/logout form with ProfileField and busy state', () => {
		const idle = render(LogoutMenuForm, {
			props: {
				profileId: 'alice-profile',
				pending: false,
				onSubmit: () => {}
			}
		});
		expect(idle.body).toContain('method="POST"');
		expect(idle.body).toContain('action="/auth/logout"');
		expect(idle.body).toContain('name="__profile_id" value="alice-profile"');
		expect(idle.body).toContain('Sign out');
		expect(idle.body).toContain('aria-busy="false"');

		const busy = render(LogoutMenuForm, {
			props: {
				profileId: 'alice-profile',
				pending: true,
				onSubmit: () => {}
			}
		});
		expect(busy.body).toContain('aria-disabled="true"');
		expect(busy.body).toContain('aria-busy="true"');
		expect(busy.body).toContain('data-pending-trigger');
		expect(busy.body).not.toMatch(/<button\b[^>]*\sdisabled(?:=""|(?=[\s>]))/);
	});

	it('notifies sibling tabs and calls update() without error when /auth/logout redirects 303', async () => {
		const pending: boolean[] = [];
		const closeMenu = vi.fn();
		const announceError = vi.fn();
		const notifyLogout = vi.fn();
		const update = vi.fn().mockResolvedValue(undefined);

		const submit = createLogoutSubmit({
			setPending: (value) => pending.push(value),
			closeMenu,
			announceError,
			notifyLogout
		});

		const callback = submit({} as never);
		expect(pending).toEqual([true]);

		await (callback as (arg: unknown) => Promise<void>)({
			update,
			result: { type: 'redirect', status: 303, location: '/login?manual=1' }
		});

		expect(closeMenu).toHaveBeenCalledWith({ restoreFocus: false });
		expect(announceError).not.toHaveBeenCalled();
		expect(notifyLogout).toHaveBeenCalledTimes(1);
		expect(update).toHaveBeenCalledTimes(1);
		expect(pending).toEqual([true, false]);
	});

	it('cancels repeated logout submissions while pending and recovers pending state after error or thrown update()', async () => {
		let isPending = false;
		const closeMenu = vi.fn();
		const announceError = vi.fn();
		const notifyLogout = vi.fn();
		const update = vi.fn();

		const submit = createLogoutSubmit({
			isPending: () => isPending,
			setPending: (next) => {
				isPending = next;
			},
			closeMenu,
			announceError,
			notifyLogout
		});

		const firstRun = submit({} as never);
		expect(isPending).toBe(true);

		// Repeated activation while pending cancels immediately
		const cancelDuplicate = vi.fn();
		expect(submit({ cancel: cancelDuplicate } as never)).toBeUndefined();
		expect(cancelDuplicate).toHaveBeenCalledTimes(1);

		// Also cancels when submitter carries aria-disabled="true"
		const cancelAriaDisabled = vi.fn();
		const ariaDisabledBtn = {
			getAttribute: (name: string) => (name === 'aria-disabled' ? 'true' : null)
		} as unknown as HTMLElement;
		expect(
			submit({ submitter: ariaDisabledBtn, cancel: cancelAriaDisabled } as never)
		).toBeUndefined();
		expect(cancelAriaDisabled).toHaveBeenCalledTimes(1);

		await (firstRun as (arg: unknown) => Promise<void>)({
			update,
			result: {
				type: 'error',
				status: 409,
				error: {
					message: 'This page belongs to a different profile. Reload before continuing.'
				}
			}
		});

		expect(isPending).toBe(false);
		expect(closeMenu).toHaveBeenCalledWith({ restoreFocus: true });
		expect(announceError).toHaveBeenCalledWith(
			'This page belongs to a different profile. Reload before continuing.'
		);
		expect(notifyLogout).not.toHaveBeenCalled();
		expect(update).not.toHaveBeenCalled();

		// Thrown update() also restores focus and recovers pending state so retry succeeds
		const thrownRun = submit({} as never);
		expect(isPending).toBe(true);
		await (thrownRun as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockRejectedValue(new Error('Navigation aborted')),
			result: { type: 'redirect', status: 303, location: '/login?manual=1' }
		});
		expect(isPending).toBe(false);
		expect(closeMenu).toHaveBeenLastCalledWith({ restoreFocus: true });
		expect(announceError).toHaveBeenLastCalledWith('Navigation aborted');

		// Subsequent retry succeeds cleanly after recovery
		const retryUpdate = vi.fn().mockResolvedValue(undefined);
		const retryRun = submit({} as never);
		await (retryRun as (arg: unknown) => Promise<void>)({
			update: retryUpdate,
			result: { type: 'redirect', status: 303, location: '/login?manual=1' }
		});
		expect(isPending).toBe(false);
		expect(retryUpdate).toHaveBeenCalledTimes(1);
	});

	it('renders compact header classes when inline is true while keeping menu defaults when omitted', () => {
		const menuDefault = render(LogoutMenuForm, {
			props: {
				profileId: 'alice-profile',
				onSubmit: () => {}
			}
		});
		expect(menuDefault.body).toContain('border-t border-surface-300-700/40 pt-2');

		const inlineHeader = render(LogoutMenuForm, {
			props: {
				profileId: 'alice-profile',
				inline: true,
				onSubmit: () => {}
			}
		});
		expect(inlineHeader.body).toContain('inline-flex shrink-0');
		expect(inlineHeader.body).toContain('btn btn-sm btn-reflow min-h-11');
		expect(inlineHeader.body).not.toContain('border-t');
	});
});
