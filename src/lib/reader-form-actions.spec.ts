import { describe, expect, it, vi } from 'vitest';
import {
	createMarkReadSubmit,
	createPendingActionSubmit,
	createSourceEditSubmit,
	createUndoDecisionSubmit,
	isTerminalUndoErrorStatus,
	parseUndoFormIds,
	shouldReloadPendingAction,
	shouldResetPendingForm
} from './reader-form-actions';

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

		// 409 failure rolls back optimistic restore and skips invalidateAll.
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
		expect(clearedKeys).toEqual(['undo-decision-9']);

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

	it('forwards HTTP failure status and payload to onFailure in createUndoDecisionSubmit', async () => {
		const onFailure = vi.fn();
		const rollback = vi.fn();
		const formData = new FormData();
		formData.set('id', '17');

		const submit = createUndoDecisionSubmit({
			key: 'undo-decision-17-1',
			setPending: () => {},
			startOptimistic: () => ({ rollback }),
			clearUndoKey: () => {},
			announceError: () => {},
			onFailure
		});

		const runFailure = submit({ formData, submitter: null } as never);
		await (runFailure as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: {
				type: 'failure',
				status: 409,
				data: { message: 'Only the latest decision can be undone', error: true }
			}
		});

		expect(rollback).toHaveBeenCalledTimes(1);
		expect(onFailure).toHaveBeenCalledWith({
			status: 409,
			data: { message: 'Only the latest decision can be undone', error: true },
			formData
		});
	});

	it('parses batch decisions JSON IDs and distinguishes terminal 404/409 Undo conflicts from retryable 500 errors', async () => {
		const clearUndoKey = vi.fn();
		const clearUndoSnapshots = vi.fn();
		const beforeOptimisticIds: number[][] = [];
		const formData = new FormData();
		formData.set(
			'decisions',
			JSON.stringify([
				{ id: 17, decision_id: 91 },
				{ id: 18, decision_id: 92 }
			])
		);

		expect(parseUndoFormIds(formData)).toEqual([17, 18]);

		const submit = createUndoDecisionSubmit({
			key: 'undo-decision-91-92',
			setPending: () => {},
			startOptimistic: () => ({ rollback: () => {} }),
			clearUndoKey,
			announceError: () => {},
			onBeforeOptimistic: ({ ids }) => {
				beforeOptimisticIds.push(ids);
			},
			onFailure: ({ status, formData: failedForm }) => {
				if (isTerminalUndoErrorStatus(status)) {
					clearUndoSnapshots(parseUndoFormIds(failedForm));
					clearUndoKey('undo-decision-91-92');
				}
			}
		});

		// Transient 500 failure keeps banner and snapshots intact so the reader can retry Undo.
		const run500 = submit({ formData, submitter: null } as never);
		await (run500 as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: {
				type: 'failure',
				status: 500,
				data: { message: 'Engine temporarily unavailable', error: true }
			}
		});
		expect(beforeOptimisticIds).toEqual([[17, 18]]);
		expect(clearUndoKey).not.toHaveBeenCalled();
		expect(clearUndoSnapshots).not.toHaveBeenCalled();

		// Terminal 409 conflict drops the un-undoable banner and snapshots immediately.
		const run409 = submit({ formData, submitter: null } as never);
		await (run409 as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: {
				type: 'failure',
				status: 409,
				data: { message: 'Only the latest decision can be undone', error: true }
			}
		});
		expect(clearUndoSnapshots).toHaveBeenCalledWith([17, 18]);
		expect(clearUndoKey).toHaveBeenCalledWith('undo-decision-91-92');
	});
});
