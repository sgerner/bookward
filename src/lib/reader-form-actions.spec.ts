import { describe, expect, it, vi } from 'vitest';
import {
	createMarkReadSubmit,
	createPendingActionSubmit,
	createSourceEditSubmit,
	createUndoDecisionSubmit,
	isTerminalUndoErrorStatus,
	shouldReloadPendingAction,
	shouldResetPendingForm
} from './reader-form-actions';

function runUndoSubmit(
	handler: ReturnType<typeof createUndoDecisionSubmit>,
	formData: FormData
) {
	return handler({
		formData,
		action: new URL('http://bookward.test/?/undoDecision'),
		formElement: {} as HTMLFormElement,
		submitter: null,
		cancel: vi.fn(),
		controller: new AbortController()
	} as never);
}

describe('reader-form-actions enhancers and reload policy', () => {
	it('reloads only catalog-wide actions, non-empty Goodreads RSS syncs, candidate-owning source disables, or completed audits', () => {
		const emptyForm = new FormData();

		for (const reloadKey of [
			'sync',
			'csv-import',
			'goodreads-csv',
			'rebuild-embeddings',
			'restore-backup'
		]) {
			expect(
				shouldReloadPendingAction({
					key: reloadKey,
					formData: emptyForm
				})
			).toBe(true);
		}

		for (const deltaOnlyKey of [
			'shortlist-save-7',
			'pass-7',
			'maybe-7',
			'shortlist-remove-7',
			'shortlist-import-7',
			'shortlist-digest',
			'source',
			'source-filters-7',
			'source-lifecycle-7',
			'source-refresh-7',
			'source-schedule',
			'librarr',
			'embeddings',
			'google-books',
			'llm-rerank',
			'create-api-token',
			'revoke-api-token-4',
			'digest-settings',
			'digest-run',
			'digest-test-discord',
			'retry-digest-1',
			'create-backup',
			'compact-storage',
			'storage-retention',
			'evidence-rotation'
		]) {
			expect(
				shouldReloadPendingAction({
					key: deltaOnlyKey,
					formData: emptyForm
				})
			).toBe(false);
		}

		// Goodreads RSS: non-empty connect reloads; blank URL or disconnectGoodreads skips reload.
		const connectForm = new FormData();
		connectForm.set('url', 'https://www.goodreads.com/review/list_rss/123');
		expect(
			shouldReloadPendingAction({
				key: 'goodreads-rss',
				action: new URL('http://bookward.test/?/connectGoodreads'),
				formData: connectForm
			})
		).toBe(true);
		expect(
			shouldReloadPendingAction({
				key: 'goodreads-rss',
				action: new URL('http://bookward.test/?/disconnectGoodreads'),
				formData: connectForm
			})
		).toBe(false);
		expect(
			shouldReloadPendingAction({
				key: 'goodreads-rss',
				action: new URL('http://bookward.test/?/connectGoodreads'),
				formData: new FormData()
			})
		).toBe(false);
		expect(
			shouldReloadPendingAction({
				key: 'goodreads-rss',
				formData: connectForm,
				resultData: { reloadWorkspace: false }
			})
		).toBe(false);

		// Source toggle: skips reload unless server or active candidate check flags it.
		expect(
			shouldReloadPendingAction({
				key: 'toggle-source-9',
				formData: emptyForm,
				resultData: { reloadWorkspace: false },
				shouldReloadSourceToggle: () => false
			})
		).toBe(false);
		expect(
			shouldReloadPendingAction({
				key: 'toggle-source-9',
				formData: emptyForm,
				resultData: { reloadWorkspace: false },
				shouldReloadSourceToggle: () => true
			})
		).toBe(true);
		expect(
			shouldReloadPendingAction({
				key: 'toggle-default',
				formData: emptyForm,
				resultData: { reloadWorkspace: true }
			})
		).toBe(true);

		// Catalog audit: skips reload while active, reloads once complete.
		expect(
			shouldReloadPendingAction({
				key: 'catalog-audit-full',
				formData: emptyForm,
				resultData: { reloadWorkspace: false }
			})
		).toBe(false);
		expect(
			shouldReloadPendingAction({
				key: 'catalog-audit-full',
				formData: emptyForm,
				resultData: { reloadWorkspace: true }
			})
		).toBe(true);
	});

	it('resets only one-shot creation/upload forms on success and preserves stateful forms', () => {
		expect(shouldResetPendingForm('source')).toBe(true);
		expect(shouldResetPendingForm('create-api-token')).toBe(true);
		expect(shouldResetPendingForm('csv-import')).toBe(true);
		expect(shouldResetPendingForm('goodreads-csv')).toBe(true);
		expect(shouldResetPendingForm('restore-backup')).toBe(true);

		expect(shouldResetPendingForm('librarr')).toBe(false);
		expect(shouldResetPendingForm('digest-settings')).toBe(false);
		expect(shouldResetPendingForm('source-filters-7')).toBe(false);
		expect(shouldResetPendingForm('shortlist-save-7')).toBe(false);
	});

	it('skips invalidateAll on createUndoDecisionSubmit success and rolls back on 409 failure or network error', async () => {
		const pendingCalls: Array<[string, boolean]> = [];
		const clearedKeys: string[] = [];
		const announcedErrors: string[] = [];
		const commit = vi.fn();
		const rollback = vi.fn();
		const onSuccess = vi.fn();

		const submit = createUndoDecisionSubmit({
			key: 'undo-decision-9',
			setPending: (key, val) => pendingCalls.push([key, val]),
			startOptimistic: () => ({ commit, rollback }),
			clearUndoKey: (key) => clearedKeys.push(key),
			announceError: (msg) => announcedErrors.push(msg),
			onSuccess
		});

		const updateSuccess = vi.fn().mockResolvedValue(undefined);
		const runSuccess = submit({ formData: new FormData() } as never);
		await (runSuccess as (arg: unknown) => Promise<void>)({
			update: updateSuccess,
			result: {
				type: 'success',
				status: 200,
				data: {
					message: 'Decision undone.',
					delta: { books: [{ id: 9, status: 'recommended' }] }
				}
			}
		});

		expect(updateSuccess).toHaveBeenCalledWith({
			reset: false,
			navigate: false,
			invalidateAll: false
		});
		expect(clearedKeys).toEqual(['undo-decision-9']);
		expect(onSuccess).toHaveBeenCalledWith(
			{
				message: 'Decision undone.',
				delta: { books: [{ id: 9, status: 'recommended' }] }
			},
			expect.any(FormData)
		);
		expect(commit).toHaveBeenCalledTimes(1);
		expect(rollback).not.toHaveBeenCalled();

		// 409 failure rolls back optimistic restore, dismisses the stale Undo banner, and skips invalidateAll.
		const updateFailure = vi.fn().mockResolvedValue(undefined);
		const runFailure = submit({ formData: new FormData() } as never);
		await (runFailure as (arg: unknown) => Promise<void>)({
			update: updateFailure,
			result: {
				type: 'failure',
				status: 409,
				data: { message: 'Only the latest decision can be undone', error: true }
			}
		});

		expect(rollback).toHaveBeenCalledTimes(1);
		expect(updateFailure).toHaveBeenCalledWith({
			reset: false,
			navigate: false,
			invalidateAll: false
		});
		expect(clearedKeys).toEqual(['undo-decision-9', 'undo-decision-9']);

		// Unexpected error announces error without calling update().
		const updateError = vi.fn();
		const runError = submit({ formData: new FormData() } as never);
		await (runError as (arg: unknown) => Promise<void>)({
			update: updateError,
			result: {
				type: 'error',
				error: new Error('Network unreachable')
			}
		});
		expect(rollback).toHaveBeenCalledTimes(2);
		expect(updateError).not.toHaveBeenCalled();
		expect(announcedErrors).toEqual(['Network unreachable']);
		expect(pendingCalls.at(-1)).toEqual(['undo-decision-9', false]);
	});

	it('passes invalidateAll: false for delta actions, clears transient secret inputs, and forwards failure data in createPendingActionSubmit', async () => {
		const pendingCalls: Array<[string, boolean]> = [];
		const onSuccess = vi.fn();
		const onFailureData = vi.fn();
		const announceError = vi.fn();
		const commit = vi.fn();
		const rollback = vi.fn();

		const passwordInput = { value: 'super-secret' };
		const clearCheckbox = { checked: true };
		const mockFormElement = {
			querySelectorAll: (selector: string) => {
				if (selector === 'input[type="password"]') return [passwordInput];
				if (selector.includes('input[type="checkbox"]')) return [clearCheckbox];
				return [];
			}
		} as unknown as HTMLFormElement;

		const settingsSubmit = createPendingActionSubmit({
			key: 'google-books',
			setPending: (key, val) => pendingCalls.push([key, val]),
			startOptimistic: () => ({ commit, rollback }),
			announceError,
			onSuccess,
			onFailureData
		});

		const update = vi.fn().mockResolvedValue(undefined);
		const callback = settingsSubmit({
			action: new URL('http://bookward.test/?/configureGoogleBooks'),
			formData: new FormData(),
			formElement: mockFormElement,
			submitter: null
		} as never);
		await (callback as (arg: unknown) => Promise<void>)({
			update,
			result: {
				type: 'success',
				status: 200,
				data: {
					message: 'Saved.',
					delta: { profile: { google_books_api_key_set: true } }
				}
			}
		});

		expect(update).toHaveBeenCalledWith({
			reset: false,
			navigate: false,
			invalidateAll: false
		});
		expect(passwordInput.value).toBe('');
		expect(clearCheckbox.checked).toBe(false);
		expect(onSuccess).toHaveBeenCalledWith(
			expect.objectContaining({
				key: 'google-books',
				reloadedWorkspace: false,
				data: {
					message: 'Saved.',
					delta: { profile: { google_books_api_key_set: true } }
				}
			})
		);
		expect(commit).toHaveBeenCalledTimes(1);

		// Failure forwards partial delta/state (e.g., Goodreads RSS saved before sync failed) and rolls back.
		const failUpdate = vi.fn().mockResolvedValue(undefined);
		const failCallback = settingsSubmit({
			action: new URL('http://bookward.test/?/connectGoodreads'),
			formData: new FormData(),
			formElement: mockFormElement,
			submitter: null
		} as never);
		await (failCallback as (arg: unknown) => Promise<void>)({
			update: failUpdate,
			result: {
				type: 'failure',
				status: 502,
				data: {
					message: 'Sync failed',
					delta: { profile: { goodreads_rss_last_status: 'failed' } }
				}
			}
		});
		expect(rollback).toHaveBeenCalledTimes(1);
		expect(failUpdate).toHaveBeenCalledWith({
			reset: false,
			navigate: false,
			invalidateAll: false
		});
		expect(onFailureData).toHaveBeenCalledWith(
			expect.objectContaining({
				key: 'google-books',
				data: {
					message: 'Sync failed',
					delta: { profile: { goodreads_rss_last_status: 'failed' } }
				}
			})
		);

		// Sync action passes invalidateAll: true.
		const syncSubmit = createPendingActionSubmit({
			key: 'sync',
			setPending: () => {},
			announceError
		});
		const syncUpdate = vi.fn().mockResolvedValue(undefined);
		const syncCallback = syncSubmit({
			action: new URL('http://bookward.test/?/runSync'),
			formData: new FormData(),
			formElement: mockFormElement,
			submitter: null
		} as never);
		await (syncCallback as (arg: unknown) => Promise<void>)({
			update: syncUpdate,
			result: {
				type: 'success',
				status: 200,
				data: { message: 'Refreshed.', reloadWorkspace: true }
			}
		});
		expect(syncUpdate).toHaveBeenCalledWith({
			reset: false,
			navigate: false,
			invalidateAll: true
		});
	});

	it('preserves draft and open panel on createSourceEditSubmit failure and applies delta without reload on success', async () => {
		const drafts = new Map<number, { label: string; url: string }>();
		const openState = new Map<number, boolean>();
		const pendingCalls: Array<[string, boolean]> = [];
		const onSuccess = vi.fn();
		const announceError = vi.fn();

		const submit = createSourceEditSubmit({
			sourceId: 14,
			setPending: (key, val) => pendingCalls.push([key, val]),
			saveDraft: (id, draft) => drafts.set(id, draft),
			clearDraft: (id) => drafts.delete(id),
			setOpen: (id, open) => openState.set(id, open),
			announceError,
			onSuccess
		});

		const failForm = new FormData();
		failForm.set('label', 'Edited Feed');
		failForm.set('url', 'https://bad.example/feed');
		const failUpdate = vi.fn().mockResolvedValue(undefined);
		const runFail = submit({ formData: failForm } as never);
		expect(drafts.get(14)).toEqual({
			label: 'Edited Feed',
			url: 'https://bad.example/feed'
		});
		expect(openState.get(14)).toBe(true);

		await (runFail as (arg: unknown) => Promise<void>)({
			update: failUpdate,
			result: {
				type: 'failure',
				status: 400,
				data: { message: 'No recognizable books', error: true }
			}
		});
		expect(failUpdate).toHaveBeenCalledWith({
			reset: false,
			navigate: false,
			invalidateAll: false
		});
		// Reader draft and open edit panel remain intact on failure!
		expect(drafts.get(14)).toEqual({
			label: 'Edited Feed',
			url: 'https://bad.example/feed'
		});
		expect(openState.get(14)).toBe(true);
		expect(onSuccess).not.toHaveBeenCalled();

		// Succeeding clears draft, closes panel, forwards delta, and skips invalidateAll.
		const okForm = new FormData();
		okForm.set('label', 'Valid Feed');
		okForm.set('url', 'https://good.example/feed.xml');
		const okUpdate = vi.fn().mockResolvedValue(undefined);
		const runOk = submit({ formData: okForm } as never);
		await (runOk as (arg: unknown) => Promise<void>)({
			update: okUpdate,
			result: {
				type: 'success',
				status: 200,
				data: {
					message: 'Source updated.',
					delta: { sourceUpsert: { id: 14, name: 'Valid Feed' } }
				}
			}
		});
		expect(okUpdate).toHaveBeenCalledWith({
			reset: false,
			navigate: false,
			invalidateAll: false
		});
		expect(drafts.has(14)).toBe(false);
		expect(openState.get(14)).toBe(false);
		expect(onSuccess).toHaveBeenCalledWith(
			{
				message: 'Source updated.',
				delta: { sourceUpsert: { id: 14, name: 'Valid Feed' } }
			},
			okForm
		);
		expect(pendingCalls.at(-1)).toEqual(['edit-source-14', false]);
	});

	it('keeps createMarkReadSubmit error and rollback semantics when update() throws', async () => {
		const errors: string[] = [];
		const rollback = vi.fn();
		const commit = vi.fn();
		const submit = createMarkReadSubmit({
			bookId: 19,
			setError: (msg) => errors.push(msg),
			setPending: () => {},
			startOptimistic: () => ({ rollback, commit }),
			onSuccess: () => {}
		});
		const run = submit({ formData: new FormData(), submitter: null } as never);
		await (run as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockRejectedValue(new Error('Client apply failed')),
			result: { type: 'success', status: 200, data: { message: 'Marked Read.' } }
		});
		expect(rollback).toHaveBeenCalledTimes(1);
		expect(commit).not.toHaveBeenCalled();
		expect(errors.at(-1)).toBe('Client apply failed');
	});

	it('orders onBeforeOptimistic, startOptimistic, onAfterOptimistic, and onFinally for focus handoff and rollback', async () => {
		const events: string[] = [];
		const undoSubmit = createUndoDecisionSubmit<Record<string, unknown>, { token: string }>({
			key: 'undo-99',
			setPending: (_key, val) => events.push(`pending:${val}`),
			onBeforeOptimistic: () => {
				events.push('before');
				return { token: 'snap-99' };
			},
			startOptimistic: () => {
				events.push('optimistic');
				return {
					commit: () => events.push('commit'),
					rollback: () => events.push('rollback')
				};
			},
			onAfterOptimistic: (state) => events.push(`after:${state.token}`),
			clearUndoKey: () => events.push('clearUndo'),
			announceError: () => {},
			onSuccess: () => events.push('onSuccess'),
			onFinally: ({ failed, state }) => {
				events.push(`finally:${failed}:${state.token}`);
			}
		});

		const runUndoOk = undoSubmit({ formData: new FormData(), submitter: null } as never);
		expect(events).toEqual(['before', 'pending:true', 'optimistic', 'after:snap-99']);
		await (runUndoOk as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: { type: 'success', status: 200, data: {} }
		});
		expect(events).toEqual([
			'before',
			'pending:true',
			'optimistic',
			'after:snap-99',
			'clearUndo',
			'onSuccess',
			'commit',
			'pending:false',
			'finally:false:snap-99'
		]);

		events.length = 0;
		const pendingSubmit = createPendingActionSubmit<Record<string, unknown>, { card: number }>({
			key: 'pass-42',
			setPending: (_key, val) => events.push(`pending:${val}`),
			onBeforeOptimistic: () => {
				events.push('before');
				return { card: 42 };
			},
			startOptimistic: () => {
				events.push('optimistic');
				return {
					rollback: () => events.push('rollback')
				};
			},
			onAfterOptimistic: (state) => events.push(`after:${state.card}`),
			announceError: () => {},
			onFinally: ({ failed, state }) => {
				events.push(`finally:${failed}:${state.card}`);
			}
		});
		const runPendingFail = pendingSubmit({
			action: new URL('http://bookward.test/?/decide'),
			formData: new FormData(),
			submitter: null
		} as never);
		await (runPendingFail as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: { type: 'failure', status: 500, data: { message: 'Boom' } }
		});
		expect(events).toEqual([
			'before',
			'pending:true',
			'optimistic',
			'after:42',
			'rollback',
			'pending:false',
			'finally:true:42'
		]);
	});
});

describe('Undo decision form enhancement', () => {
	it('treats HTTP 404 and 409 as terminal stale Undo statuses and 5xx as transient', () => {
		expect(isTerminalUndoErrorStatus(404)).toBe(true);
		expect(isTerminalUndoErrorStatus(409)).toBe(true);
		expect(isTerminalUndoErrorStatus(400)).toBe(false);
		expect(isTerminalUndoErrorStatus(500)).toBe(false);
		expect(isTerminalUndoErrorStatus(502)).toBe(false);
		expect(isTerminalUndoErrorStatus(503)).toBe(false);
		expect(isTerminalUndoErrorStatus(undefined)).toBe(false);
	});

	it('commits optimistic state and clears Undo banner on 200 success', async () => {
		const commit = vi.fn();
		const rollback = vi.fn();
		const clearUndoKey = vi.fn();
		const clearUndoSnapshots = vi.fn();
		const setPending = vi.fn();
		const announceError = vi.fn();
		const update = vi.fn().mockResolvedValue(undefined);

		const submit = createUndoDecisionSubmit({
			key: 'undo-12-88',
			setPending,
			startOptimistic: () => ({ commit, rollback }),
			clearUndoKey,
			clearUndoSnapshots,
			announceError
		});

		const formData = new FormData();
		formData.append('id', '12');
		formData.append('decision_id', '88');

		const callback = await runUndoSubmit(submit, formData);
		await callback!({
			result: {
				type: 'success',
				status: 200,
				data: { message: 'Decision undone.' }
			},
			update,
			action: new URL('http://bookward.test/?/undoDecision'),
			formData,
			formElement: {} as HTMLFormElement
		} as never);

		expect(setPending).toHaveBeenNthCalledWith(1, 'undo-12-88', true);
		expect(setPending).toHaveBeenNthCalledWith(2, 'undo-12-88', false);
		expect(update).toHaveBeenCalledWith({
			reset: false,
			navigate: false,
			invalidateAll: false
		});
		expect(commit).toHaveBeenCalledTimes(1);
		expect(rollback).not.toHaveBeenCalled();
		expect(clearUndoKey).toHaveBeenCalledWith('undo-12-88');
		expect(announceError).not.toHaveBeenCalled();
	});

	it.each([404, 409])(
		'rolls back optimistic state and dismisses the Undo banner on terminal HTTP %i failure',
		async (status) => {
			const commit = vi.fn();
			const rollback = vi.fn();
			const clearUndoKey = vi.fn();
			const clearUndoSnapshots = vi.fn();
			const announceError = vi.fn();
			const update = vi.fn().mockResolvedValue(undefined);

			const submit = createUndoDecisionSubmit({
				key: 'undo-7-21-8-22',
				setPending: vi.fn(),
				startOptimistic: () => ({ commit, rollback }),
				clearUndoKey,
				clearUndoSnapshots,
				announceError
			});

			const formData = new FormData();
			formData.append('id', '7');
			formData.append('id', '8');
			formData.append('decision_id', '21');
			formData.append('decision_id', '22');

			const callback = await runUndoSubmit(submit, formData);
			await callback!({
				result: {
					type: 'failure',
					status,
					data: { message: 'Only the latest decision can be undone' }
				},
				update,
				action: new URL('http://bookward.test/?/undoDecision'),
				formData,
				formElement: {} as HTMLFormElement
			} as never);

			expect(rollback).toHaveBeenCalledTimes(1);
			expect(commit).not.toHaveBeenCalled();
			expect(clearUndoKey).toHaveBeenCalledWith('undo-7-21-8-22');
			expect(clearUndoSnapshots).toHaveBeenCalledWith([7, 8]);
			expect(update).toHaveBeenCalledWith({
				reset: false,
				navigate: false,
				invalidateAll: false
			});
		}
	);

	it('rolls back optimistic state and dismisses the Undo banner on terminal HTTP 409 error result', async () => {
		const rollback = vi.fn();
		const clearUndoKey = vi.fn();
		const clearUndoSnapshots = vi.fn();
		const announceError = vi.fn();
		const update = vi.fn();

		const submit = createUndoDecisionSubmit({
			key: 'undo-15-91',
			setPending: vi.fn(),
			startOptimistic: () => ({ rollback }),
			clearUndoKey,
			clearUndoSnapshots,
			announceError
		});

		const formData = new FormData();
		formData.append('id', '15');
		formData.append('decision_id', '91');

		const callback = await runUndoSubmit(submit, formData);
		await callback!({
			result: {
				type: 'error',
				status: 409,
				error: { message: 'Candidate moved since decision.' }
			},
			update,
			action: new URL('http://bookward.test/?/undoDecision'),
			formData,
			formElement: {} as HTMLFormElement
		} as never);

		expect(rollback).toHaveBeenCalledTimes(1);
		expect(clearUndoKey).toHaveBeenCalledWith('undo-15-91');
		expect(clearUndoSnapshots).toHaveBeenCalledWith([15]);
		expect(announceError).toHaveBeenCalledWith('Candidate moved since decision.');
		expect(update).not.toHaveBeenCalled();
	});

	it.each([500, 502, 503])(
		'rolls back optimistic state while keeping the Undo banner mounted on transient HTTP %i failure',
		async (status) => {
			const rollback = vi.fn();
			const clearUndoKey = vi.fn();
			const clearUndoSnapshots = vi.fn();
			const announceError = vi.fn();
			const update = vi.fn().mockResolvedValue(undefined);

			const submit = createUndoDecisionSubmit({
				key: 'undo-19-105',
				setPending: vi.fn(),
				startOptimistic: () => ({ rollback }),
				clearUndoKey,
				clearUndoSnapshots,
				announceError
			});

			const formData = new FormData();
			formData.append('id', '19');
			formData.append('decision_id', '105');

			const callback = await runUndoSubmit(submit, formData);
			await callback!({
				result: {
					type: 'failure',
					status,
					data: { message: 'Recommendation engine temporarily unavailable.' }
				},
				update,
				action: new URL('http://bookward.test/?/undoDecision'),
				formData,
				formElement: {} as HTMLFormElement
			} as never);

			expect(rollback).toHaveBeenCalledTimes(1);
			expect(clearUndoKey).not.toHaveBeenCalled();
			expect(clearUndoSnapshots).not.toHaveBeenCalled();
			expect(update).toHaveBeenCalledWith({
				reset: false,
				navigate: false,
				invalidateAll: false
			});
		}
	);

	it('rolls back optimistic state and keeps the Undo banner mounted on thrown network errors', async () => {
		const rollback = vi.fn();
		const clearUndoKey = vi.fn();
		const clearUndoSnapshots = vi.fn();
		const announceError = vi.fn();

		const submit = createUndoDecisionSubmit({
			key: 'undo-23-114',
			setPending: vi.fn(),
			startOptimistic: () => ({ rollback }),
			clearUndoKey,
			clearUndoSnapshots,
			announceError
		});

		const formData = new FormData();
		formData.append('id', '23');
		formData.append('decision_id', '114');

		const callback = await runUndoSubmit(submit, formData);
		await callback!({
			result: {
				type: 'success',
				status: 200
			},
			update: vi.fn().mockRejectedValue(new Error('Network connection lost.')),
			action: new URL('http://bookward.test/?/undoDecision'),
			formData,
			formElement: {} as HTMLFormElement
		} as never);

		expect(rollback).toHaveBeenCalledTimes(1);
		expect(clearUndoKey).not.toHaveBeenCalled();
		expect(clearUndoSnapshots).not.toHaveBeenCalled();
		expect(announceError).toHaveBeenCalledWith('Network connection lost.');
	});

	it('runs onBeforeOptimistic with parsed ids before optimistic mutation and reports failed/terminalConflict outcomes after setPending(false)', async () => {
		const events: string[] = [];
		const submitter = {} as HTMLElement;

		const submit = createUndoDecisionSubmit<Record<string, unknown>, { token: string }>({
			key: 'undo-31-140',
			setPending: (_key, pending) => {
				events.push(`pending:${pending}`);
			},
			onBeforeOptimistic: ({ ids, submitter: receivedSubmitter }) => {
				expect(ids).toEqual([31]);
				expect(receivedSubmitter).toBe(submitter);
				events.push('onBeforeOptimistic');
				return { token: 'handoff-31' };
			},
			startOptimistic: () => {
				events.push('startOptimistic');
				return {
					rollback: () => {
						events.push('rollback');
					}
				};
			},
			onAfterOptimistic: (state) => {
				events.push(`onAfterOptimistic:${state.token}`);
			},
			clearUndoKey: () => {
				events.push('clearUndoKey');
			},
			clearUndoSnapshots: () => {
				events.push('clearUndoSnapshots');
			},
			announceError: vi.fn(),
			onFailure: ({ status, terminalConflict, ids }) => {
				events.push(`onFailure:${status}:${terminalConflict}:${ids.join(',')}`);
			},
			onFinally: async ({ failed, terminalConflict, submitter: finalSubmitter, state }) => {
				expect(finalSubmitter).toBe(submitter);
				events.push(`onFinally:${failed}:${terminalConflict}:${state.token}`);
			}
		});

		const formData = new FormData();
		formData.append('id', '31');
		formData.append('decision_id', '140');

		const callback = await submit({
			formData,
			action: new URL('http://bookward.test/?/undoDecision'),
			formElement: {} as HTMLFormElement,
			submitter,
			cancel: vi.fn(),
			controller: new AbortController()
		} as never);

		await callback!({
			result: {
				type: 'failure',
				status: 409,
				data: { message: 'Only the latest decision can be undone' }
			},
			update: vi.fn().mockResolvedValue(undefined),
			action: new URL('http://bookward.test/?/undoDecision'),
			formData,
			formElement: {} as HTMLFormElement
		} as never);

		expect(events).toEqual([
			'onBeforeOptimistic',
			'pending:true',
			'startOptimistic',
			'onAfterOptimistic:handoff-31',
			'rollback',
			'clearUndoSnapshots',
			'clearUndoKey',
			'onFailure:409:true:31',
			'pending:false',
			'onFinally:true:true:handoff-31'
		]);
	});
});
