import { describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import MarkReadErrorAlert from './MarkReadErrorAlert.svelte';
import { createMarkReadSubmit } from '#lib/reader-form-actions.js';

describe('MarkReadErrorAlert and createMarkReadSubmit', () => {
	it('renders nothing when empty and renders an inline alert inside the dialog when set', () => {
		const empty = render(MarkReadErrorAlert, { props: { message: '' } });
		expect(empty.body).not.toContain('role="alert"');

		const shown = render(MarkReadErrorAlert, {
			props: {
				message: "Bookward's recommendation engine is unavailable.",
				transitionDuration: 0
			}
		});
		expect(shown.body).toContain('id="mark-read-error"');
		expect(shown.body).toContain('role="alert"');
		expect(shown.body).toContain("Bookward's recommendation engine is unavailable.");

		const customId = render(MarkReadErrorAlert, {
			props: {
				id: 'custom-mark-read-error',
				message: 'Database busy, try again.',
				transitionDuration: 0
			}
		});
		expect(customId.body).toContain('id="custom-mark-read-error"');
	});

	it('rolls back optimistic state and sets inline modal error on failure or error without closing', async () => {
		const errors: string[] = [];
		const pendingCalls: Array<[string, boolean]> = [];
		const rollback = vi.fn();
		const commit = vi.fn();
		const onSuccess = vi.fn();

		const submit = createMarkReadSubmit({
			bookId: 42,
			setError: (msg) => errors.push(msg),
			setPending: (key, val) => pendingCalls.push([key, val]),
			startOptimistic: () => ({ rollback, commit }),
			onSuccess
		});

		const callback = submit({
			formData: new FormData(),
			submitter: null
		} as never);
		expect(errors).toEqual(['']);
		expect(pendingCalls).toEqual([['shortlist-read-42', true]]);

		const update = vi.fn();
		await (callback as (arg: unknown) => Promise<void>)({
			update,
			result: {
				type: 'failure',
				status: 503,
				data: { message: "Bookward's recommendation engine is unavailable.", error: true }
			}
		});

		expect(rollback).toHaveBeenCalledTimes(1);
		expect(commit).not.toHaveBeenCalled();
		expect(onSuccess).not.toHaveBeenCalled();
		expect(update).not.toHaveBeenCalled();
		expect(errors.at(-1)).toBe("Bookward's recommendation engine is unavailable.");
		expect(pendingCalls.at(-1)).toEqual(['shortlist-read-42', false]);
	});

	it('commits optimistic state and clears reading history cache on success', async () => {
		const errors: string[] = [];
		const commit = vi.fn();
		const rollback = vi.fn();
		const onSuccess = vi.fn();
		const update = vi.fn().mockResolvedValue(undefined);

		const submit = createMarkReadSubmit({
			bookId: 42,
			setError: (msg) => errors.push(msg),
			setPending: () => {},
			startOptimistic: () => ({ rollback, commit }),
			onSuccess
		});

		const callback = submit({
			formData: new FormData(),
			submitter: null
		} as never);
		await (callback as (arg: unknown) => Promise<void>)({
			update,
			result: { type: 'success', status: 200, data: { message: 'Marked as read.' } }
		});

		expect(update).toHaveBeenCalledWith({
			reset: false,
			navigate: false,
			invalidateAll: false
		});
		expect(onSuccess).toHaveBeenCalledWith(
			{ message: 'Marked as read.' },
			expect.any(FormData)
		);
		expect(commit).toHaveBeenCalledTimes(1);
		expect(rollback).not.toHaveBeenCalled();
		expect(errors).toEqual(['']);
	});

	it('propagates active view while keeping delta-only non-invalidating update on success', async () => {
		const update = vi.fn().mockResolvedValue(undefined);
		const onSuccess = vi.fn();
		const action = new URL('http://afterword.test/?/markRead');
		const formData = new FormData();

		const submit = createMarkReadSubmit({
			bookId: 9,
			getView: () => 'saved',
			setError: () => {},
			setPending: () => {},
			startOptimistic: () => {},
			onSuccess
		});

		const callback = submit({
			action,
			formData,
			submitter: null
		} as never);
		expect(action.search).toBe('?/markRead');
		expect(formData.get('view')).toBe('saved');

		await (callback as (arg: unknown) => Promise<void>)({
			update,
			result: { type: 'success', status: 200, data: { message: 'Marked Read.' } }
		});
		expect(update).toHaveBeenCalledWith({
			reset: false,
			navigate: false,
			invalidateAll: false
		});
		expect(onSuccess).toHaveBeenCalledWith({ message: 'Marked Read.' }, formData);
	});
});
