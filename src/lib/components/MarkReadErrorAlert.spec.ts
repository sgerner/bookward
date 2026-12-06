import { describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import MarkReadErrorAlert from './MarkReadErrorAlert.svelte';
import MarkReadModal from './reader/MarkReadModal.svelte';
import type { PageBook } from './reader/types.js';
import { createMarkReadSubmit } from '#lib/reader-form-actions.js';
import {
	FUTURE_READ_DATE_MESSAGE,
	READ_DATE_INPUT_VALIDATION_MESSAGE
} from '#lib/reading-history-dates.js';

const sampleBook: PageBook = {
	id: 42,
	title: 'The Last Contract of Isako',
	author: 'Fonda Lee',
	status: 'shortlist',
	cover_url: null
} as unknown as PageBook;

describe('MarkReadErrorAlert and createMarkReadSubmit', () => {
	it('renders nothing when empty and renders an inline alert with id="mark-read-error" when set', () => {
		const empty = render(MarkReadErrorAlert, { props: { message: '' } });
		expect(empty.body).not.toContain('role="alert"');
		expect(empty.body).not.toContain('id="mark-read-error"');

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
				id: 'custom-mark-read-alert',
				message: READ_DATE_INPUT_VALIDATION_MESSAGE,
				transitionDuration: 0
			}
		});
		expect(customId.body).toContain('id="custom-mark-read-alert"');
	});

	it('wires aria-invalid and error-first aria-describedby on #mark-read-date only for date errors and locks controls while pending', () => {
		const baseProps = {
			book: sampleBook,
			isPending: () => false,
			submitMarkRead: () => () => {},
			motionDuration: () => 0,
			onClose: () => {}
		};

		for (const dateError of [READ_DATE_INPUT_VALIDATION_MESSAGE, FUTURE_READ_DATE_MESSAGE]) {
			const withDateError = render(MarkReadModal, {
				props: {
					...baseProps,
					error: dateError
				}
			}).body;
			expect(withDateError).toContain('id="mark-read-date-error"');
			expect(withDateError).toContain('id="mark-read-date"');
			expect(withDateError).toContain('aria-invalid="true"');
			expect(withDateError).toContain(
				'aria-describedby="mark-read-date-error mark-read-date-hint"'
			);
			expect(withDateError).toContain('sm:w-72');
		}

		const withServer503 = render(MarkReadModal, {
			props: {
				...baseProps,
				error: "Bookward's recommendation engine is unavailable."
			}
		}).body;
		expect(withServer503).toContain('id="mark-read-error"');
		expect(withServer503).not.toContain('aria-invalid="true"');
		expect(withServer503).toMatch(
			/id="mark-read-date"[^>]*aria-describedby="mark-read-date-hint"/
		);

		const whilePending = render(MarkReadModal, {
			props: {
				...baseProps,
				isPending: (key: string) => key === 'shortlist-read-42'
			}
		}).body;
		expect(whilePending).toMatch(
			/id="mark-read-date"[^>]*readonly(?:=""|(?=[\s>]))[^>]*aria-busy="true"/
		);
		expect(whilePending).not.toMatch(/id="mark-read-date"[^>]*\sdisabled(?:=""|(?=[\s>]))/);
		expect(whilePending).toMatch(
			/aria-label="Close Mark Read dialog"[^>]*\sdisabled(?:=""|(?=[\s>]))/
		);
		expect(whilePending).toMatch(
			/<button[^>]*\sdisabled(?:=""|(?=[\s>]))[^>]*>Not yet<\/button>/
		);
		expect(whilePending).toMatch(
			/type="submit"[^>]*aria-disabled="true"[^>]*aria-busy="true"/
		);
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
