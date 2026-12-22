import { describe, expect, it, vi } from 'vitest';
import { READ_DATE_INPUT_VALIDATION_MESSAGE } from '#lib/reading-history-dates.js';
import { createLibrarrWaitlistSubmit } from './librarr-waitlist-form-action';
import { createMarkReadSubmit } from './mark-read-form-action';
import { createSourceEditSubmit } from './source-edit-form-action';
import {
	createPendingActionSubmit,
	createUndoDecisionSubmit,
	isTerminalUndoErrorStatus,
	parseUndoFormIds,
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
			'paste-source',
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
			'embeddings-test',
			'google-books',
			'llm-rerank',
			'llm-rerank-test',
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
		expect(shouldResetPendingForm('paste-source')).toBe(true);
		expect(
			shouldResetPendingForm('paste-source', {
				pastedSourceImport: { id: 1, name: 'Clean', imported: 3, skipped: 0 }
			})
		).toBe(true);
		expect(
			shouldResetPendingForm('paste-source', {
				pastedSourceImport: { id: 1, name: 'Partial', imported: 3, skipped: 2 }
			})
		).toBe(false);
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

		// testLlmRerank uses llm-rerank-test pending key, skips startOptimistic, and preserves unsaved password inputs.
		pendingCalls.length = 0;
		const llmOptimistic = vi.fn();
		const llmOnSuccess = vi.fn();
		const llmPasswordInput = { value: 'sk-unsaved-draft' };
		const llmClearCheckbox = { checked: true };
		const llmFormElement = {
			querySelectorAll: (selector: string) => {
				if (selector === 'input[type="password"]') return [llmPasswordInput];
				if (selector.includes('input[type="checkbox"]')) return [llmClearCheckbox];
				return [];
			}
		} as unknown as HTMLFormElement;
		const llmSubmit = createPendingActionSubmit({
			key: 'llm-rerank',
			setPending: (key, val) => pendingCalls.push([key, val]),
			startOptimistic: llmOptimistic,
			announceError,
			onSuccess: llmOnSuccess
		});
		const llmTestUpdate = vi.fn().mockResolvedValue(undefined);
		const llmTestCallback = llmSubmit({
			action: new URL('http://bookward.test/?/testLlmRerank'),
			formData: new FormData(),
			formElement: llmFormElement,
			submitter: null
		} as never);
		expect(pendingCalls).toEqual([['llm-rerank-test', true]]);
		expect(llmOptimistic).not.toHaveBeenCalled();
		await (llmTestCallback as (arg: unknown) => Promise<void>)({
			update: llmTestUpdate,
			result: {
				type: 'success',
				status: 200,
				data: { message: 'LLM connection verified (gpt-4o-mini).' }
			}
		});
		expect(llmTestUpdate).toHaveBeenCalledWith({
			reset: false,
			navigate: false,
			invalidateAll: false
		});
		expect(llmPasswordInput.value).toBe('sk-unsaved-draft');
		expect(llmClearCheckbox.checked).toBe(true);
		expect(llmOnSuccess).toHaveBeenCalledWith(
			expect.objectContaining({
				key: 'llm-rerank-test',
				reloadedWorkspace: false
			})
		);
		expect(pendingCalls).toEqual([
			['llm-rerank-test', true],
			['llm-rerank-test', false]
		]);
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

	it('validates plain-text read_at via parseOptionalReadAtInput in createMarkReadSubmit before optimistic updates and focuses invalid #mark-read-date', async () => {
		const errors: string[] = [];
		const pendingCalls: Array<[string, boolean]> = [];
		const startOptimistic = vi.fn(() => ({}));
		const focusDateInput = vi.fn();
		const mockDateInput = {
			focus: focusDateInput,
			getAttribute: (name: string) =>
				name === 'aria-invalid' &&
				(errors.at(-1)?.includes('YYYY') || errors.at(-1)?.includes('future'))
					? 'true'
					: null
		};
		const mockFormElement = {
			querySelector: (selector: string) =>
				selector.includes('input[name="read_at"]') ? mockDateInput : null
		} as unknown as HTMLFormElement;

		const submit = createMarkReadSubmit({
			bookId: 88,
			setError: (msg) => errors.push(msg),
			setPending: (key, val) => pendingCalls.push([key, val]),
			startOptimistic,
			onSuccess: () => {}
		});

		for (const invalidValue of ['202605', '2026-02-30', '2999-01-01']) {
			const cancel = vi.fn();
			const formData = new FormData();
			formData.set('read_at', invalidValue);
			const result = submit({
				formData,
				formElement: mockFormElement,
				submitter: null,
				cancel
			} as never);
			expect(result).toBeUndefined();
			expect(cancel).toHaveBeenCalledTimes(1);
		}

		expect(pendingCalls).toEqual([]);
		expect(startOptimistic).not.toHaveBeenCalled();
		expect(focusDateInput).toHaveBeenCalledTimes(3);
		expect(errors).toEqual([
			'Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).',
			'Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).',
			'Completion date cannot be in the future.'
		]);

		// Valid slash-separated partial date populates timezone and proceeds to optimistic submit
		const validCancel = vi.fn();
		const validForm = new FormData();
		validForm.set('read_at', '2024/06');
		const runValid = submit({
			formData: validForm,
			formElement: mockFormElement,
			submitter: null,
			cancel: validCancel
		} as never);

		expect(validCancel).not.toHaveBeenCalled();
		expect(String(validForm.get('timezone') ?? '').length).toBeGreaterThan(0);
		expect(pendingCalls).toEqual([['shortlist-read-88', true]]);
		expect(startOptimistic).toHaveBeenCalledTimes(1);

		await (runValid as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: { type: 'success', status: 200, data: { message: 'Marked Read.' } }
		});
		expect(pendingCalls).toEqual([
			['shortlist-read-88', true],
			['shortlist-read-88', false]
		]);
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

	it('delegates workspace reloads to options.reloadWorkspace and passes invalidateAll: false to update()', async () => {
		for (const [key, actionPath, hasResultReloadFlag, expectsReset] of [
			['csv-import', '/?/importCsv', false, true],
			['paste-source', '/?/pasteSource', false, true],
			['source-opml', '/?/importOpml', true, false],
			['restore-backup', '/?/restoreBackup', false, true],
			['goodreads-rss', '/?/connectGoodreads', true, false],
			['rebuild-embeddings', '/?/rebuildEmbeddings', false, false],
			['sync', '/?/runSync', false, false],
			['audit-catalog', '/?/auditCatalog', true, false],
			['retry-catalog-audit', '/?/retryCatalogAudit', true, false]
		] as const) {
			const order: string[] = [];
			const reloadWorkspace = vi.fn(async () => {
				order.push('reloadWorkspace');
			});
			const update = vi.fn(async (opts: unknown) => {
				order.push(`update:${JSON.stringify(opts)}`);
			});
			const onSuccess = vi.fn(({ reloadedWorkspace }: { reloadedWorkspace: boolean }) => {
				order.push(`onSuccess:${reloadedWorkspace}`);
			});
			const submit = createPendingActionSubmit<Record<string, unknown>>({
				key,
				setPending: () => {},
				announceError: () => {},
				reloadWorkspace,
				onSuccess
			});

			const run = submit({
				action: new URL(`http://bookward.test${actionPath}`),
				formData: new FormData(),
				formElement: { querySelectorAll: () => [], reset: () => {} } as never,
				submitter: null
			} as never);
			await (run as (arg: unknown) => Promise<void>)({
				update,
				result: {
					type: 'success',
					status: 200,
					data: {
						message: 'Done',
						...(hasResultReloadFlag ? { reloadWorkspace: true } : {})
					}
				}
			});

			expect(reloadWorkspace).toHaveBeenCalledTimes(1);
			expect(order[0]).toBe('reloadWorkspace');
			expect(update).toHaveBeenCalledWith({
				reset: expectsReset,
				navigate: false,
				invalidateAll: false
			});
			expect(order.at(-1)).toBe('onSuccess:true');
		}
	});

	it('cancels duplicate submissions across all enhancers while pending and recovers pending state after failure so retries succeed', async () => {
		const pendingKeys = new Set<string>();
		const setPending = (key: string, pending: boolean) => {
			if (pending) pendingKeys.add(key);
			else pendingKeys.delete(key);
		};
		const isPending = (key: string) => pendingKeys.has(key);

		// 1. createMarkReadSubmit: blocks repeated activation while in flight, recovers after failure, and succeeds on retry
		const markReadErrors: string[] = [];
		const markReadSuccess = vi.fn();
		const markReadSubmit = createMarkReadSubmit({
			bookId: 77,
			isPending,
			setError: (msg) => markReadErrors.push(msg),
			setPending,
			startOptimistic: () => ({}),
			onSuccess: markReadSuccess
		});

		const inFlightMarkRead = markReadSubmit({
			formData: new FormData(),
			submitter: null
		} as never);
		expect(pendingKeys.has('shortlist-read-77')).toBe(true);

		const cancelMarkReadDup = vi.fn();
		expect(
			markReadSubmit({
				formData: new FormData(),
				submitter: null,
				cancel: cancelMarkReadDup
			} as never)
		).toBeUndefined();
		expect(cancelMarkReadDup).toHaveBeenCalledTimes(1);

		await (inFlightMarkRead as (arg: unknown) => Promise<void>)({
			update: vi.fn(),
			result: { type: 'failure', status: 500, data: { message: 'Database locked' } }
		});
		expect(pendingKeys.has('shortlist-read-77')).toBe(false);
		expect(markReadErrors.at(-1)).toBe('Database locked');

		// Retry after failure succeeds cleanly
		const retryMarkRead = markReadSubmit({
			formData: new FormData(),
			submitter: null
		} as never);
		await (retryMarkRead as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: { type: 'success', status: 200, data: { message: 'Marked Read.' } }
		});
		expect(pendingKeys.has('shortlist-read-77')).toBe(false);
		expect(markReadSuccess).toHaveBeenCalledTimes(1);

		// Invalid or future read_at dates cancel before setPending or startOptimistic runs
		const guardedErrors: string[] = [];
		const guardedPending = vi.fn();
		const guardedOptimistic = vi.fn();
		const guardedSubmit = createMarkReadSubmit({
			bookId: 88,
			setError: (msg) => guardedErrors.push(msg),
			setPending: guardedPending,
			startOptimistic: guardedOptimistic,
			onSuccess: vi.fn()
		});

		for (const [invalidDate, expectedMessage] of [
			['not-a-date', 'Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).'],
			['2024-02-30', 'Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).'],
			['2999-01-01', 'Completion date cannot be in the future.'],
			['2999-06', 'Completion date cannot be in the future.']
		] as const) {
			guardedErrors.length = 0;
			const invalidForm = new FormData();
			invalidForm.set('read_at', invalidDate);
			invalidForm.set('timezone', 'UTC');
			const cancelInvalid = vi.fn();
			const resultHandler = guardedSubmit({
				formData: invalidForm,
				submitter: null,
				cancel: cancelInvalid
			} as never);
			expect(resultHandler).toBeUndefined();
			expect(cancelInvalid).toHaveBeenCalledTimes(1);
			expect(guardedErrors).toEqual([expectedMessage]);
			expect(guardedPending).not.toHaveBeenCalled();
			expect(guardedOptimistic).not.toHaveBeenCalled();
		}

		// Valid partial or full dates pass pre-validation and run optimistic update
		const validForm = new FormData();
		validForm.set('read_at', '2024-05');
		validForm.set('timezone', 'UTC');
		const cancelValid = vi.fn();
		const validHandler = guardedSubmit({
			formData: validForm,
			submitter: null,
			cancel: cancelValid
		} as never);
		expect(validHandler).toEqual(expect.any(Function));
		expect(cancelValid).not.toHaveBeenCalled();
		expect(guardedPending).toHaveBeenCalledWith('shortlist-read-88', true);
		expect(guardedOptimistic).toHaveBeenCalledTimes(1);

		// 2. createUndoDecisionSubmit: blocks duplicate activation while pending and recovers after error
		const undoSubmit = createUndoDecisionSubmit({
			key: 'undo-77',
			isPending,
			setPending,
			startOptimistic: () => ({}),
			clearUndoKey: () => {},
			announceError: () => {}
		});
		const inFlightUndo = undoSubmit({ formData: new FormData(), submitter: null } as never);
		expect(pendingKeys.has('undo-77')).toBe(true);
		const cancelUndoDup = vi.fn();
		expect(
			undoSubmit({ formData: new FormData(), submitter: null, cancel: cancelUndoDup } as never)
		).toBeUndefined();
		expect(cancelUndoDup).toHaveBeenCalledTimes(1);
		await (inFlightUndo as (arg: unknown) => Promise<void>)({
			update: vi.fn(),
			result: { type: 'error', error: new Error('Offline') }
		});
		expect(pendingKeys.has('undo-77')).toBe(false);

		// 3. createPendingActionSubmit: blocks duplicate activation, recovers after thrown update(), and allows retry
		const syncSuccess = vi.fn();
		const syncSubmit = createPendingActionSubmit({
			key: 'sync',
			isPending,
			setPending,
			announceError: () => {},
			onSuccess: syncSuccess
		});
		const inFlightSync = syncSubmit({
			action: new URL('http://bookward.test/?/runSync'),
			formData: new FormData(),
			submitter: null
		} as never);
		expect(pendingKeys.has('sync')).toBe(true);

		const cancelPending = vi.fn();
		expect(
			syncSubmit({
				action: new URL('http://bookward.test/?/runSync'),
				formData: new FormData(),
				submitter: null,
				cancel: cancelPending
			} as never)
		).toBeUndefined();
		expect(cancelPending).toHaveBeenCalledTimes(1);

		await (inFlightSync as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockRejectedValue(new Error('Invalidate failed')),
			result: { type: 'success', status: 200, data: { reloadWorkspace: true } }
		});
		expect(pendingKeys.has('sync')).toBe(false);
		expect(syncSuccess).not.toHaveBeenCalled();

		const retrySync = syncSubmit({
			action: new URL('http://bookward.test/?/runSync'),
			formData: new FormData(),
			submitter: null
		} as never);
		await (retrySync as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: { type: 'success', status: 200, data: { reloadWorkspace: true } }
		});
		expect(pendingKeys.has('sync')).toBe(false);
		expect(syncSuccess).toHaveBeenCalledTimes(1);

		// 3b. llm-rerank / llm-rerank-test mutually block duplicate submissions while either action is pending
		const llmSubmit = createPendingActionSubmit({
			key: 'llm-rerank',
			isPending,
			setPending,
			announceError: () => {}
		});
		const inFlightLlmTest = llmSubmit({
			action: new URL('http://bookward.test/?/testLlmRerank'),
			formData: new FormData(),
			submitter: null
		} as never);
		expect(pendingKeys.has('llm-rerank-test')).toBe(true);
		const cancelDupTest = vi.fn();
		expect(
			llmSubmit({
				action: new URL('http://bookward.test/?/testLlmRerank'),
				formData: new FormData(),
				submitter: null,
				cancel: cancelDupTest
			} as never)
		).toBeUndefined();
		expect(cancelDupTest).toHaveBeenCalledTimes(1);
		const cancelConcurrentSave = vi.fn();
		expect(
			llmSubmit({
				action: new URL('http://bookward.test/?/configureLlmRerank'),
				formData: new FormData(),
				submitter: null,
				cancel: cancelConcurrentSave
			} as never)
		).toBeUndefined();
		expect(cancelConcurrentSave).toHaveBeenCalledTimes(1);
		await (inFlightLlmTest as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: { type: 'success', status: 200, data: { message: 'Verified.' } }
		});
		expect(pendingKeys.has('llm-rerank-test')).toBe(false);

		// 3c. embeddings / embeddings-test mutually block duplicate submissions, skip startOptimistic, and preserve transient secret inputs
		const embPasswordInput = { value: 'sk-unsaved-embedding-key' };
		const embClearCheckbox = { checked: true };
		const embFormElement = {
			querySelectorAll: (selector: string) => {
				if (selector === 'input[type="password"]') return [embPasswordInput];
				if (selector.includes('input[type="checkbox"]')) return [embClearCheckbox];
				return [];
			}
		} as unknown as HTMLFormElement;
		const embStartOptimistic = vi.fn(() => ({ commit: vi.fn(), rollback: vi.fn() }));
		const embeddingsSubmit = createPendingActionSubmit({
			key: 'embeddings',
			isPending,
			setPending,
			startOptimistic: embStartOptimistic,
			announceError: () => {}
		});
		const inFlightEmbeddingsTest = embeddingsSubmit({
			action: new URL('http://bookward.test/?/testEmbeddings'),
			formData: new FormData(),
			formElement: embFormElement,
			submitter: null
		} as never);
		expect(pendingKeys.has('embeddings-test')).toBe(true);
		expect(embStartOptimistic).not.toHaveBeenCalled();
		const cancelDupEmbeddingsTest = vi.fn();
		expect(
			embeddingsSubmit({
				action: new URL('http://bookward.test/?/testEmbeddings'),
				formData: new FormData(),
				formElement: embFormElement,
				submitter: null,
				cancel: cancelDupEmbeddingsTest
			} as never)
		).toBeUndefined();
		expect(cancelDupEmbeddingsTest).toHaveBeenCalledTimes(1);
		const cancelConcurrentEmbeddingsSave = vi.fn();
		expect(
			embeddingsSubmit({
				action: new URL('http://bookward.test/?/configureEmbeddings'),
				formData: new FormData(),
				formElement: embFormElement,
				submitter: null,
				cancel: cancelConcurrentEmbeddingsSave
			} as never)
		).toBeUndefined();
		expect(cancelConcurrentEmbeddingsSave).toHaveBeenCalledTimes(1);
		await (inFlightEmbeddingsTest as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: {
				type: 'success',
				status: 200,
				data: { message: 'Embedding connection verified.' }
			}
		});
		expect(pendingKeys.has('embeddings-test')).toBe(false);
		expect(embPasswordInput.value).toBe('sk-unsaved-embedding-key');
		expect(embClearCheckbox.checked).toBe(true);

		// 3d. librarr / librarr-test mutually block duplicate submissions, skip startOptimistic, and preserve unsaved API key input
		const librarrKeyInput = { value: 'librarr-unsaved-k1' };
		const librarrFormElement = {
			querySelectorAll: (selector: string) =>
				selector === 'input[type="password"]' ? [librarrKeyInput] : []
		} as unknown as HTMLFormElement;
		const librarrStartOptimistic = vi.fn(() => ({ commit: vi.fn(), rollback: vi.fn() }));
		const librarrSubmit = createPendingActionSubmit({
			key: 'librarr',
			isPending,
			setPending,
			startOptimistic: librarrStartOptimistic,
			announceError: () => {}
		});
		const inFlightLibrarrTest = librarrSubmit({
			action: new URL('http://bookward.test/?/testLibrar'),
			formData: new FormData(),
			formElement: librarrFormElement,
			submitter: null
		} as never);
		expect(pendingKeys.has('librarr-test')).toBe(true);
		expect(librarrStartOptimistic).not.toHaveBeenCalled();
		const cancelDupLibrarrTest = vi.fn();
		expect(
			librarrSubmit({
				action: new URL('http://bookward.test/?/testLibrar'),
				formData: new FormData(),
				formElement: librarrFormElement,
				submitter: null,
				cancel: cancelDupLibrarrTest
			} as never)
		).toBeUndefined();
		expect(cancelDupLibrarrTest).toHaveBeenCalledTimes(1);
		const cancelConcurrentLibrarrSave = vi.fn();
		expect(
			librarrSubmit({
				action: new URL('http://bookward.test/?/configureLibrar'),
				formData: new FormData(),
				formElement: librarrFormElement,
				submitter: null,
				cancel: cancelConcurrentLibrarrSave
			} as never)
		).toBeUndefined();
		expect(cancelConcurrentLibrarrSave).toHaveBeenCalledTimes(1);
		await (inFlightLibrarrTest as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: {
				type: 'success',
				status: 200,
				data: { message: 'Librarr connection verified (audiobook · 14 ms).' }
			}
		});
		expect(pendingKeys.has('librarr-test')).toBe(false);
		expect(librarrKeyInput.value).toBe('librarr-unsaved-k1');

		// 3d. paste-source / paste-source-preview use separate pending keys, mutually block, and preview does not reload or reset
		const pasteReload = vi.fn().mockResolvedValue(undefined);
		const pastePreviewUpdate = vi.fn().mockResolvedValue(undefined);
		const pasteOnSuccess = vi.fn();
		const pasteSubmit = createPendingActionSubmit({
			key: 'paste-source',
			isPending,
			setPending,
			reloadWorkspace: pasteReload,
			onSuccess: pasteOnSuccess,
			announceError: () => {}
		});
		const inFlightPastePreview = pasteSubmit({
			action: new URL('http://bookward.test/?/previewPasteSource'),
			formData: new FormData(),
			submitter: null
		} as never);
		expect(pendingKeys.has('paste-source-preview')).toBe(true);
		expect(pendingKeys.has('paste-source')).toBe(false);
		const cancelConcurrentPasteImport = vi.fn();
		expect(
			pasteSubmit({
				action: new URL('http://bookward.test/?/pasteSource'),
				formData: new FormData(),
				submitter: null,
				cancel: cancelConcurrentPasteImport
			} as never)
		).toBeUndefined();
		expect(cancelConcurrentPasteImport).toHaveBeenCalledTimes(1);
		await (inFlightPastePreview as (arg: unknown) => Promise<void>)({
			update: pastePreviewUpdate,
			result: {
				type: 'success',
				status: 200,
				data: { message: 'Found 2 books.' }
			}
		});
		expect(pendingKeys.has('paste-source-preview')).toBe(false);
		expect(pasteReload).not.toHaveBeenCalled();
		expect(pastePreviewUpdate).toHaveBeenCalledWith({
			reset: false,
			navigate: false,
			invalidateAll: false
		});
		expect(pasteOnSuccess).toHaveBeenCalledWith(
			expect.objectContaining({
				key: 'paste-source-preview',
				reloadedWorkspace: false
			})
		);
		expect(shouldResetPendingForm('paste-source-preview')).toBe(false);
		expect(
			shouldReloadPendingAction({
				key: 'paste-source-preview',
				formData: new FormData()
			})
		).toBe(false);

		// 3e. csv-import / csv-import-preview use separate pending keys, mutually block, and preview does not reload or reset
		const csvReload = vi.fn().mockResolvedValue(undefined);
		const csvPreviewUpdate = vi.fn().mockResolvedValue(undefined);
		const csvOnSuccess = vi.fn();
		const csvSubmit = createPendingActionSubmit({
			key: 'csv-import',
			isPending,
			setPending,
			reloadWorkspace: csvReload,
			onSuccess: csvOnSuccess,
			announceError: () => {}
		});
		const inFlightCsvPreview = csvSubmit({
			action: new URL('http://bookward.test/?/previewCsv'),
			formData: new FormData(),
			submitter: null
		} as never);
		expect(pendingKeys.has('csv-import-preview')).toBe(true);
		expect(pendingKeys.has('csv-import')).toBe(false);
		const cancelConcurrentCsvImport = vi.fn();
		expect(
			csvSubmit({
				action: new URL('http://bookward.test/?/importCsv'),
				formData: new FormData(),
				submitter: null,
				cancel: cancelConcurrentCsvImport
			} as never)
		).toBeUndefined();
		expect(cancelConcurrentCsvImport).toHaveBeenCalledTimes(1);
		await (inFlightCsvPreview as (arg: unknown) => Promise<void>)({
			update: csvPreviewUpdate,
			result: {
				type: 'success',
				status: 200,
				data: { message: 'Detected Goodreads · 412 books ready.' }
			}
		});
		expect(pendingKeys.has('csv-import-preview')).toBe(false);
		expect(csvReload).not.toHaveBeenCalled();
		expect(csvPreviewUpdate).toHaveBeenCalledWith({
			reset: false,
			navigate: false,
			invalidateAll: false
		});
		expect(csvOnSuccess).toHaveBeenCalledWith(
			expect.objectContaining({
				key: 'csv-import-preview',
				reloadedWorkspace: false
			})
		);
		expect(shouldResetPendingForm('csv-import-preview')).toBe(false);
		expect(
			shouldReloadPendingAction({
				key: 'csv-import-preview',
				formData: new FormData()
			})
		).toBe(false);

		// 4. createSourceEditSubmit: blocks aria-disabled="true" or isPending duplicate submits and recovers after error
		const ariaDisabledSubmitter = {
			getAttribute: (name: string) => (name === 'aria-disabled' ? 'true' : null)
		} as unknown as HTMLElement;
		const cancelEdit = vi.fn();
		const editSubmit = createSourceEditSubmit({
			sourceId: 5,
			isPending,
			setPending,
			saveDraft: () => {},
			clearDraft: () => {},
			setOpen: () => {},
			announceError: () => {}
		});
		expect(
			editSubmit({
				formData: new FormData(),
				submitter: ariaDisabledSubmitter,
				cancel: cancelEdit
			} as never)
		).toBeUndefined();
		expect(cancelEdit).toHaveBeenCalledTimes(1);
		expect(pendingKeys.has('edit-source-5')).toBe(false);

		const inFlightEdit = editSubmit({ formData: new FormData(), submitter: null } as never);
		expect(pendingKeys.has('edit-source-5')).toBe(true);
		const cancelEditInFlight = vi.fn();
		expect(
			editSubmit({ formData: new FormData(), submitter: null, cancel: cancelEditInFlight } as never)
		).toBeUndefined();
		expect(cancelEditInFlight).toHaveBeenCalledTimes(1);
		await (inFlightEdit as (arg: unknown) => Promise<void>)({
			update: vi.fn(),
			result: { type: 'error', error: new Error('Feed check timed out') }
		});
		expect(pendingKeys.has('edit-source-5')).toBe(false);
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
		expect(onFailure).toHaveBeenCalledWith(expect.objectContaining({
			status: 409,
			terminalConflict: true,
			ids: [17],
			data: { message: 'Only the latest decision can be undone', error: true },
			formData
		}));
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

	it('updates client state in memory, forwards fresh and duplicate messages, and rolls back on failure in createLibrarrWaitlistSubmit', async () => {
		const pendingCalls: Array<[string, boolean]> = [];
		const errors: string[] = [];
		const messages: string[] = [];
		const commit = vi.fn();
		const rollback = vi.fn();
		const onSuccess = vi.fn();
		const flushTelemetry = vi.fn().mockResolvedValue(undefined);
		let currentlyPending = false;

		const submit = createLibrarrWaitlistSubmit({
			bookId: 42,
			isPending: (key) => key === 'import-42' && currentlyPending,
			setError: (msg) => errors.push(msg),
			setMessage: (msg) => messages.push(msg),
			setPending: (key, pending) => {
				currentlyPending = pending;
				pendingCalls.push([key, pending]);
			},
			startOptimistic: () => ({ commit, rollback }),
			flushTelemetry,
			onSuccess
		});

		const formData = new FormData();
		formData.set('id', '42');
		formData.set('media_type', 'ebook');

		const updateSuccess = vi.fn().mockResolvedValue(undefined);
		const runFirst = submit({
			action: new URL('http://bookward.test/?/importLibrar'),
			formData,
			formElement: {} as HTMLFormElement,
			submitter: null,
			cancel: vi.fn(),
			controller: new AbortController()
		} as never);

		// Duplicate click while in flight cancels immediately.
		const cancelDuplicate = vi.fn();
		const blockedWhilePending = submit({
			action: new URL('http://bookward.test/?/importLibrar'),
			formData,
			formElement: {} as HTMLFormElement,
			submitter: null,
			cancel: cancelDuplicate,
			controller: new AbortController()
		} as never);
		expect(blockedWhilePending).toBeUndefined();
		expect(cancelDuplicate).toHaveBeenCalledTimes(1);

		await (runFirst as (arg: unknown) => Promise<void>)({
			update: updateSuccess,
			result: {
				type: 'success',
				status: 200,
				data: {
					message: 'Book added to the Librarr wishlist.',
					delta: { books: [{ id: 42, status: 'imported' }] }
				}
			}
		});

		expect(updateSuccess).toHaveBeenCalledWith({
			reset: false,
			navigate: false,
			invalidateAll: false
		});
		expect(messages).toEqual(['', 'Book added to the Librarr wishlist.']);
		expect(onSuccess).toHaveBeenCalledWith(
			{
				message: 'Book added to the Librarr wishlist.',
				delta: { books: [{ id: 42, status: 'imported' }] }
			},
			formData
		);
		expect(flushTelemetry).toHaveBeenCalledTimes(1);
		expect(commit).toHaveBeenCalledTimes(1);
		expect(commit).toHaveBeenCalledWith(
			expect.objectContaining({
				type: 'success',
				status: 200
			})
		);
		expect(rollback).not.toHaveBeenCalled();

		// Duplicate server response forwards the non-deceptive duplicate status message.
		const updateDuplicate = vi.fn().mockResolvedValue(undefined);
		const runDuplicate = submit({
			action: new URL('http://bookward.test/?/importLibrar'),
			formData,
			formElement: {} as HTMLFormElement,
			submitter: null,
			cancel: vi.fn(),
			controller: new AbortController()
		} as never);
		await (runDuplicate as (arg: unknown) => Promise<void>)({
			update: updateDuplicate,
			result: {
				type: 'success',
				status: 200,
				data: {
					message: 'Book is already on the Librarr wishlist for this format.',
					delta: { books: [{ id: 42, status: 'imported' }] }
				}
			}
		});
		expect(messages.slice(-2)).toEqual([
			'',
			'Book is already on the Librarr wishlist for this format.'
		]);

		// Failure rolls back optimistic state without calling update() or reloading workspace.
		const updateFailure = vi.fn();
		const runFailure = submit({
			action: new URL('http://bookward.test/?/importLibrar'),
			formData,
			formElement: {} as HTMLFormElement,
			submitter: null,
			cancel: vi.fn(),
			controller: new AbortController()
		} as never);
		await (runFailure as (arg: unknown) => Promise<void>)({
			update: updateFailure,
			result: {
				type: 'failure',
				status: 502,
				data: { message: 'Librarr request failed: upstream unavailable', error: true }
			}
		});
		expect(rollback).toHaveBeenCalledTimes(1);
		expect(updateFailure).not.toHaveBeenCalled();
		expect(errors.at(-1)).toBe('Librarr request failed: upstream unavailable');
		expect(pendingCalls.at(-1)).toEqual(['import-42', false]);
	});

	it('closes the modal with one toast notice on waitlist success while keeping submitter focus on failure', async () => {
		const errors: string[] = [];
		const modalMessages: string[] = [];
		const toasts: Array<{ message: string; appliedByFormUpdate: boolean }> = [];
		const onClose = vi.fn();
		let pending = false;

		const submitterButton = {
			tagName: 'BUTTON',
			isConnected: true,
			tabIndex: 0,
			disabled: false,
			hidden: false,
			parentElement: null,
			focus: vi.fn(),
			hasAttribute: () => false,
			closest: () => null,
			getAttribute: (name: string) =>
				name === 'aria-disabled' ? (pending ? 'true' : 'false') : null
		} as unknown as HTMLButtonElement;
		const fakeDoc = {
			activeElement: submitterButton,
			contains: () => true
		} as unknown as Document;
		const fakeForm = {
			ownerDocument: fakeDoc,
			querySelector: () => submitterButton
		} as unknown as HTMLFormElement;

		const submit = createLibrarrWaitlistSubmit({
			bookId: 77,
			isPending: () => pending,
			setError: (msg) => errors.push(msg),
			setMessage: (msg) => modalMessages.push(msg),
			announceToast: (message, meta) => toasts.push({ message, ...meta }),
			onClose,
			setPending: (_key, next) => {
				pending = next;
			}
		});

		const formData = new FormData();
		formData.set('id', '77');
		formData.set('media_type', 'audiobook');

		// 1. Failure keeps modal open and reconciles focus on the waitlist submitter button.
		const runFail = submit({
			action: new URL('http://bookward.test/?/importLibrar'),
			formData,
			formElement: fakeForm,
			submitter: submitterButton,
			cancel: vi.fn(),
			controller: new AbortController()
		} as never);
		// Simulate focus dropping to body while pending
		(fakeDoc as { activeElement: unknown }).activeElement = null;
		await (runFail as (arg: unknown) => Promise<void>)({
			update: vi.fn(),
			result: {
				type: 'failure',
				status: 500,
				data: { message: 'Librarr offline', error: true }
			}
		});
		expect(onClose).not.toHaveBeenCalled();
		expect(toasts).toEqual([]);
		expect(errors.at(-1)).toBe('Librarr offline');
		expect(submitterButton.focus).toHaveBeenCalledTimes(1);

		// 2. Success with form message closes modal without duplicate in-modal setMessage or focus steal.
		submitterButton.focus = vi.fn();
		(fakeDoc as { activeElement: unknown }).activeElement = submitterButton;
		modalMessages.length = 0;
		const runSuccess = submit({
			action: new URL('http://bookward.test/?/importLibrar'),
			formData,
			formElement: fakeForm,
			submitter: submitterButton,
			cancel: vi.fn(),
			controller: new AbortController()
		} as never);
		await (runSuccess as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: {
				type: 'success',
				status: 200,
				data: {
					message: 'Book added to the Librarr wishlist.',
					delta: { books: [{ id: 77, status: 'imported' }] }
				}
			}
		});
		expect(onClose).toHaveBeenCalledTimes(1);
		expect(modalMessages).toEqual(['']);
		expect(toasts).toEqual([
			{
				message: 'Book added to the Librarr wishlist.',
				appliedByFormUpdate: true
			}
		]);
		expect(submitterButton.focus).not.toHaveBeenCalled();
	});

	it('validates read_at client-side and routes server fieldErrors.read_at with focusFirstInvalidControl in createMarkReadSubmit', async () => {
		const errors: string[] = [];
		const fieldErrorsHistory: Array<Record<string, string>> = [];
		const startOptimistic = vi.fn(() => ({ rollback: vi.fn(), commit: vi.fn() }));
		const cancelClient = vi.fn();

		let dateInvalid = false;
		const focusDate = vi.fn();
		const focusSubmit = vi.fn();
		const fakeSubmitter = {
			isConnected: true,
			hasAttribute: () => false,
			getAttribute: () => null,
			focus: focusSubmit
		} as unknown as HTMLElement;
		const fakeDateInput = {
			value: '10/2024',
			isConnected: true,
			validity: { badInput: false },
			closest: () => null,
			hasAttribute: () => false,
			focus: focusDate
		} as unknown as HTMLInputElement;
		const fakeDoc = {
			activeElement: fakeSubmitter,
			body: {},
			documentElement: {}
		};
		const fakeForm = {
			ownerDocument: fakeDoc,
			closest: () => null,
			querySelector: (selector: string) => {
				if (selector === 'input[name="read_at"]') return fakeDateInput;
				if (selector.startsWith('[aria-invalid="true"]')) {
					return dateInvalid ? fakeDateInput : null;
				}
				return null;
			}
		} as unknown as HTMLFormElement;

		const submit = createMarkReadSubmit({
			bookId: 55,
			setError: (msg) => errors.push(msg),
			setFieldErrors: (fe) => {
				fieldErrorsHistory.push(fe);
				dateInvalid = Boolean(fe.read_at);
			},
			setPending: () => {},
			startOptimistic,
			onSuccess: () => {}
		});

		// 1. Client-side invalid date cancels before startOptimistic and focuses #mark-read-date
		const badFormData = new FormData();
		badFormData.set('read_at', '10/2024');
		const clientRun = submit({
			formData: badFormData,
			formElement: fakeForm,
			submitter: fakeSubmitter,
			cancel: cancelClient
		} as never);
		expect(clientRun).toBeUndefined();
		expect(cancelClient).toHaveBeenCalledTimes(1);
		expect(startOptimistic).not.toHaveBeenCalled();
		expect(fieldErrorsHistory.at(-1)).toEqual({
			read_at: 'Enter a valid completion date (YYYY, YYYY-MM, or YYYY-MM-DD).'
		});
		await Promise.resolve();
		await Promise.resolve();
		expect(focusDate).toHaveBeenCalledTimes(1);

		// 2. Server-side fieldErrors.read_at rolls back and focuses #mark-read-date
		dateInvalid = false;
		fakeDateInput.value = '2024-06-01';
		const validFormData = new FormData();
		validFormData.set('read_at', '2024-06-01');
		const serverRun = submit({
			formData: validFormData,
			formElement: fakeForm,
			submitter: fakeSubmitter,
			cancel: vi.fn()
		} as never);
		expect(startOptimistic).toHaveBeenCalledTimes(1);
		await (serverRun as (arg: unknown) => Promise<void>)({
			update: vi.fn(),
			result: {
				type: 'failure',
				status: 400,
				data: {
					message: 'Completion date cannot be in the future.',
					fieldErrors: { read_at: 'Completion date cannot be in the future.' }
				}
			}
		});
		expect(fieldErrorsHistory.at(-1)).toEqual({
			read_at: 'Completion date cannot be in the future.'
		});
		expect(errors.at(-1)).toBe('');
		expect(focusDate).toHaveBeenCalledTimes(2);
	});
});

describe('Consolidated optimistic submit lifecycle parity', () => {
	it('cancels invalid read_at badInput before pending checks in createMarkReadSubmit and populates timezone when valid', async () => {
		const errors: string[] = [];
		const isPending = vi.fn(() => true);
		const setPending = vi.fn();
		const startOptimistic = vi.fn();
		const flushTelemetry = vi.fn();

		const submit = createMarkReadSubmit({
			bookId: 55,
			isPending,
			setError: (msg) => errors.push(msg),
			setPending,
			startOptimistic,
			onSuccess: vi.fn(),
			flushTelemetry
		});

		const cancelInvalid = vi.fn();
		const badDateForm = {
			querySelector: (selector: string) =>
				selector === 'input[name="read_at"]' ? { validity: { badInput: true } } : null
		} as unknown as HTMLFormElement;

		expect(
			submit({
				formData: new FormData(),
				formElement: badDateForm,
				submitter: null,
				cancel: cancelInvalid
			} as never)
		).toBeUndefined();
		expect(cancelInvalid).toHaveBeenCalledTimes(1);
		expect(errors).toEqual([READ_DATE_INPUT_VALIDATION_MESSAGE]);
		expect(isPending).not.toHaveBeenCalled();
		expect(setPending).not.toHaveBeenCalled();
		expect(startOptimistic).not.toHaveBeenCalled();
		expect(flushTelemetry).not.toHaveBeenCalled();

		// Valid date input populates blank timezone and proceeds through lifecycle
		isPending.mockReturnValue(false);
		const validFormData = new FormData();
		const validDateForm = {
			querySelector: () => ({ validity: { badInput: false } })
		} as unknown as HTMLFormElement;
		const onSuccessResult = vi.fn();
		const validSubmit = createMarkReadSubmit({
			bookId: 55,
			isPending,
			setError: (msg) => errors.push(msg),
			setPending,
			startOptimistic,
			onSuccess: vi.fn(),
			onSuccessResult
		});

		const callback = validSubmit({
			formData: validFormData,
			formElement: validDateForm,
			submitter: null
		} as never);
		expect(String(validFormData.get('timezone') ?? '').trim().length).toBeGreaterThan(0);

		await (callback as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: { type: 'success', status: 200, data: { message: 'Marked Read.' } }
		});
		expect(onSuccessResult).toHaveBeenCalledWith({ message: 'Marked Read.' });
	});

	it('swallows startOptimistic, rollback, and flushTelemetry failures across all four optimistic enhancers', async () => {
		// 1. createMarkReadSubmit: rejected flushTelemetry + thrown startOptimistic on success, and thrown rollback on failure
		const markReadSuccess = vi.fn();
		const markReadErrors: string[] = [];
		const markReadSubmit = createMarkReadSubmit({
			bookId: 101,
			setError: (msg) => markReadErrors.push(msg),
			setPending: vi.fn(),
			startOptimistic: () => {
				throw new Error('optimistic snapshot failed');
			},
			flushTelemetry: async () => {
				throw new Error('telemetry flush rejected');
			},
			onSuccess: markReadSuccess
		});
		const runMarkRead = markReadSubmit({ formData: new FormData(), submitter: null } as never);
		await (runMarkRead as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: { type: 'success', status: 200, data: { ok: true } }
		});
		expect(markReadSuccess).toHaveBeenCalledTimes(1);
		expect(markReadErrors).toEqual(['']);

		const markReadRollbackThrow = createMarkReadSubmit({
			bookId: 102,
			setError: (msg) => markReadErrors.push(msg),
			setPending: vi.fn(),
			startOptimistic: () => ({
				rollback: () => {
					throw new Error('rollback crashed');
				}
			}),
			flushTelemetry: () => {
				throw new Error('sync telemetry throw');
			},
			onSuccess: vi.fn()
		});
		const runMarkReadFail = markReadRollbackThrow({
			formData: new FormData(),
			submitter: null
		} as never);
		await (runMarkReadFail as (arg: unknown) => Promise<void>)({
			update: vi.fn(),
			result: { type: 'failure', status: 500, data: { message: 'Save failed' } }
		});
		expect(markReadErrors.at(-1)).toBe('Save failed');

		// 2. createLibrarrWaitlistSubmit: rejected flushTelemetry + thrown rollback + reloadWorkspace ordering
		const librarrOrder: string[] = [];
		const librarrErrors: string[] = [];
		const librarrSubmit = createLibrarrWaitlistSubmit({
			bookId: 103,
			setError: (msg) => librarrErrors.push(msg),
			setMessage: (msg) => librarrOrder.push(`message:${msg}`),
			setPending: (_k, val) => librarrOrder.push(`pending:${val}`),
			startOptimistic: () => {
				librarrOrder.push('startOptimistic');
				return {
					commit: () => librarrOrder.push('commit'),
					rollback: () => {
						throw new Error('librarr rollback failed');
					}
				};
			},
			flushTelemetry: async () => {
				librarrOrder.push('flushTelemetry');
				throw new Error('librarr telemetry rejected');
			},
			onBeforeReload: () => librarrOrder.push('onBeforeReload'),
			reloadWorkspace: async () => {
				librarrOrder.push('reloadWorkspace');
			},
			onSuccess: () => librarrOrder.push('onSuccess')
		});
		const runLibrarrOk = librarrSubmit({
			action: new URL('http://bookward.test/?/importLibrar'),
			formData: new FormData(),
			submitter: null
		} as never);
		await (runLibrarrOk as (arg: unknown) => Promise<void>)({
			update: vi.fn(async (opts: unknown) => {
				librarrOrder.push(`update:${JSON.stringify(opts)}`);
			}),
			result: {
				type: 'success',
				status: 200,
				data: { reloadWorkspace: true }
			}
		});
		expect(librarrOrder).toEqual([
			'message:',
			'pending:true',
			'startOptimistic',
			'flushTelemetry',
			'onBeforeReload',
			'reloadWorkspace',
			'update:{"reset":false,"navigate":false,"invalidateAll":false}',
			'message:Book added to the Librarr wishlist.',
			'onSuccess',
			'commit',
			'pending:false'
		]);

		const runLibrarrFail = librarrSubmit({
			action: new URL('http://bookward.test/?/importLibrar'),
			formData: new FormData(),
			submitter: null
		} as never);
		await (runLibrarrFail as (arg: unknown) => Promise<void>)({
			update: vi.fn(),
			result: { type: 'failure', status: 503, data: {} }
		});
		expect(librarrErrors.at(-1)).toBe('Librarr could not waitlist that book.');

		// 3. createUndoDecisionSubmit: rejected flushTelemetry + thrown rollback still clears undo key on success and announces on failure
		const undoCleared: string[] = [];
		const undoSubmit = createUndoDecisionSubmit({
			key: 'undo-104',
			setPending: vi.fn(),
			startOptimistic: () => ({
				rollback: () => {
					throw new Error('undo rollback failed');
				}
			}),
			clearUndoKey: (key) => undoCleared.push(key),
			announceError: vi.fn(),
			flushTelemetry: () => Promise.reject(new Error('undo telemetry failed'))
		});
		const runUndo = undoSubmit({ formData: new FormData(), submitter: null } as never);
		await (runUndo as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: { type: 'success', status: 200, data: {} }
		});
		expect(undoCleared).toEqual(['undo-104']);

		// 4. createPendingActionSubmit: refreshWorkspace fallback + non-Error thrown update() fallback message
		const pendingAnnounced: string[] = [];
		const refreshWorkspace = vi.fn().mockResolvedValue(undefined);
		const pendingSubmit = createPendingActionSubmit({
			key: 'sync',
			setPending: vi.fn(),
			announceError: (msg) => pendingAnnounced.push(msg),
			refreshWorkspace,
			startOptimistic: () => ({
				rollback: () => {
					throw new Error('pending rollback failed');
				}
			}),
			flushTelemetry: () => Promise.reject(new Error('pending telemetry failed'))
		});
		const runPendingThrow = pendingSubmit({
			action: new URL('http://bookward.test/?/runSync'),
			formData: new FormData(),
			submitter: null
		} as never);
		await (runPendingThrow as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockRejectedValue('non-error rejection'),
			result: { type: 'success', status: 200, data: { reloadWorkspace: true } }
		});
		expect(refreshWorkspace).toHaveBeenCalledTimes(1);
		expect(pendingAnnounced).toEqual([
			'The request could not be completed. Your change was reverted.'
		]);
	});

	it('restores submitter focus only on failure in createMarkReadSubmit and on both outcomes with submit fallback in createLibrarrWaitlistSubmit', async () => {
		function createMockFocusEnv() {
			const body = { tagName: 'BODY' };
			const doc = {
				body,
				activeElement: null as unknown,
				querySelector: vi.fn(() => null)
			};
			const makeButton = (disabled = false) => {
				const btn = {
					tagName: 'BUTTON',
					isConnected: true,
					disabled,
					tabIndex: 0,
					getAttribute: () => null,
					focus: vi.fn(() => {
						doc.activeElement = btn;
					})
				};
				return btn;
			};
			return { doc, body, makeButton };
		}

		// createMarkReadSubmit: skips focus restore on success (modal closes), restores submitter on failure when focus dropped to body
		const markEnv = createMockFocusEnv();
		const markBtn = markEnv.makeButton();
		markEnv.doc.activeElement = markBtn;
		const markForm = { ownerDocument: markEnv.doc } as unknown as HTMLFormElement;
		const markSubmit = createMarkReadSubmit({
			bookId: 201,
			setError: vi.fn(),
			setPending: vi.fn(),
			startOptimistic: () => ({}),
			onSuccess: vi.fn()
		});

		const runMarkSuccess = markSubmit({
			formData: new FormData(),
			formElement: markForm,
			submitter: markBtn as unknown as HTMLElement
		} as never);
		markEnv.doc.activeElement = markEnv.body;
		await (runMarkSuccess as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: { type: 'success', status: 200, data: {} }
		});
		expect(markBtn.focus).not.toHaveBeenCalled();

		markEnv.doc.activeElement = markBtn;
		const runMarkFailure = markSubmit({
			formData: new FormData(),
			formElement: markForm,
			submitter: markBtn as unknown as HTMLElement
		} as never);
		markEnv.doc.activeElement = markEnv.body;
		await (runMarkFailure as (arg: unknown) => Promise<void>)({
			update: vi.fn(),
			result: { type: 'failure', status: 500, data: { message: 'Engine offline' } }
		});
		expect(markBtn.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(markEnv.doc.activeElement).toBe(markBtn);

		// createLibrarrWaitlistSubmit: restores focus after success, falling back to enabled submit button when submitter became disabled
		const librarrEnv = createMockFocusEnv();
		const primarySubmitter = librarrEnv.makeButton(false);
		const fallbackSubmitBtn = librarrEnv.makeButton(false);
		librarrEnv.doc.activeElement = primarySubmitter;
		const librarrForm = {
			ownerDocument: librarrEnv.doc,
			querySelector: (selector: string) =>
				selector === 'button[type="submit"]:not(:disabled)' ? fallbackSubmitBtn : null
		} as unknown as HTMLFormElement;
		const librarrSubmit = createLibrarrWaitlistSubmit({
			bookId: 202,
			setError: vi.fn(),
			setPending: vi.fn()
		});

		const runLibrarrSuccess = librarrSubmit({
			action: new URL('http://bookward.test/?/importLibrar'),
			formData: new FormData(),
			formElement: librarrForm,
			submitter: primarySubmitter as unknown as HTMLElement
		} as never);
		primarySubmitter.disabled = true;
		librarrEnv.doc.activeElement = librarrEnv.body;
		await (runLibrarrSuccess as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: { type: 'success', status: 200, data: { message: 'Waitlisted.' } }
		});
		expect(primarySubmitter.focus).not.toHaveBeenCalled();
		expect(fallbackSubmitBtn.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(librarrEnv.doc.activeElement).toBe(fallbackSubmitBtn);
	});

	it('closes MarkReadModal and flushes a Svelte tick before update() mutates page form state', async () => {
		const callOrder: string[] = [];
		let dialogOpen = true;
		const submit = createMarkReadSubmit({
			bookId: 21,
			setError: (msg) => {
				if (msg) callOrder.push(`error:${msg}`);
			},
			setPending: () => {},
			closeModal: () => {
				dialogOpen = false;
				callOrder.push('closeModal');
			},
			startOptimistic: () => ({
				beforeUpdate: () => {
					dialogOpen = false;
					callOrder.push('beforeUpdate');
				},
				commit: () => callOrder.push('commit'),
				rollback: () => callOrder.push('rollback')
			}),
			onSuccess: () => callOrder.push('onSuccess')
		});

		const runFailure = submit({ formData: new FormData(), submitter: null } as never);
		await (runFailure as (arg: unknown) => Promise<void>)({
			update: vi.fn(),
			result: { type: 'failure', status: 400, data: { message: 'Invalid read date.' } }
		});
		expect(dialogOpen).toBe(true);
		expect(callOrder).toEqual(['rollback', 'error:Invalid read date.']);

		callOrder.length = 0;
		const runSuccess = submit({ formData: new FormData(), submitter: null } as never);
		await (runSuccess as (arg: unknown) => Promise<void>)({
			update: vi.fn(async () => {
				expect(dialogOpen).toBe(false);
				callOrder.push('update');
			}),
			result: { type: 'success', status: 200, data: { message: 'Marked as read.' } }
		});
		expect(callOrder).toEqual([
			'closeModal',
			'beforeUpdate',
			'update',
			'onSuccess',
			'commit'
		]);
	});

	it('recovers focus via triage fallbacks in createSourceEditSubmit when a filtered edit unmounts the row, and preserves summary or manual focus otherwise', async () => {
		const body = { tagName: 'BODY' };
		const elements = new Map<string, ReturnType<typeof makeEl>>();
		const doc = {
			body,
			activeElement: null as unknown,
			querySelector: vi.fn((selector: string) => elements.get(selector) ?? null)
		};
		function makeEl(options: { tagName?: string; isConnected?: boolean; tabIndex?: number } = {}) {
			const el = {
				tagName: options.tagName ?? 'BUTTON',
				isConnected: options.isConnected ?? true,
				disabled: false,
				tabIndex: options.tabIndex ?? 0,
				getAttribute: () => null,
				hasAttribute: (name: string) => name === 'tabindex' && (options.tabIndex ?? 0) < 0,
				focus: vi.fn(() => {
					doc.activeElement = el;
				})
			};
			return el;
		}

		// 1. Detached row (e.g. URL/name edit clears Needs attention or misses search) -> focuses remaining switch, then [data-clear-source-filters]
		const detachedSubmitter = makeEl({ isConnected: true });
		const detachedSummary = makeEl({ tagName: 'SUMMARY', isConnected: true });
		const details = {
			tagName: 'DETAILS',
			open: true,
			querySelector: (sel: string) => (sel === 'summary' ? detachedSummary : null)
		};
		const formEl = {
			ownerDocument: doc,
			contains: (node: unknown) => node === detachedSubmitter,
			closest: (sel: string) => (sel === 'details' ? details : null),
			querySelector: (sel: string) =>
				sel.includes('button[type="submit"]') ? detachedSubmitter : null
		} as unknown as HTMLFormElement;

		const remainingSwitch = makeEl({ isConnected: true });
		const clearFiltersBtn = makeEl({ isConnected: true });
		const searchInput = makeEl({ tagName: 'INPUT', isConnected: true });
		elements.set('#sources-active-panel button[role="switch"]:not(:disabled)', remainingSwitch);
		elements.set('[data-clear-source-filters]', clearFiltersBtn);
		elements.set('#sources-search-input', searchInput);

		const submit = createSourceEditSubmit({
			sourceId: 42,
			setPending: vi.fn(),
			saveDraft: vi.fn(),
			clearDraft: vi.fn(),
			setOpen: (_id, open) => {
				details.open = open;
			},
			announceError: vi.fn(),
			onSuccess: vi.fn()
		});

		doc.activeElement = detachedSubmitter;
		const runDetachedToSwitch = submit({
			formData: new FormData(),
			formElement: formEl,
			submitter: detachedSubmitter as unknown as HTMLElement
		} as never);
		// Row unmounts on update
		detachedSubmitter.isConnected = false;
		detachedSummary.isConnected = false;
		doc.activeElement = body;

		await (runDetachedToSwitch as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: { type: 'success', status: 200, data: { message: 'Source updated.' } }
		});
		expect(remainingSwitch.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(remainingSwitch);

		// 2. Detached row with zero remaining switches -> focuses [data-clear-source-filters]
		elements.delete('#sources-active-panel button[role="switch"]:not(:disabled)');
		const detachedSubmitter2 = makeEl({ isConnected: true });
		const detachedSummary2 = makeEl({ tagName: 'SUMMARY', isConnected: true });
		const details2 = {
			tagName: 'DETAILS',
			open: true,
			querySelector: (sel: string) => (sel === 'summary' ? detachedSummary2 : null)
		};
		const formEl2 = {
			ownerDocument: doc,
			contains: (node: unknown) => node === detachedSubmitter2,
			closest: (sel: string) => (sel === 'details' ? details2 : null),
			querySelector: (sel: string) =>
				sel.includes('button[type="submit"]') ? detachedSubmitter2 : null
		} as unknown as HTMLFormElement;

		doc.activeElement = detachedSubmitter2;
		const runDetachedToClear = submit({
			formData: new FormData(),
			formElement: formEl2,
			submitter: detachedSubmitter2 as unknown as HTMLElement
		} as never);
		detachedSubmitter2.isConnected = false;
		detachedSummary2.isConnected = false;
		doc.activeElement = body;

		await (runDetachedToClear as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: { type: 'success', status: 200, data: { message: 'Source updated.' } }
		});
		expect(clearFiltersBtn.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(doc.activeElement).toBe(clearFiltersBtn);

		// 3. Connected row -> closes <details> and keeps summary focus ahead of triage fallbacks
		const connectedSubmitter = makeEl({ isConnected: true });
		const connectedSummary = makeEl({ tagName: 'SUMMARY', isConnected: true });
		const connectedDetails = {
			tagName: 'DETAILS',
			open: true,
			querySelector: (sel: string) => (sel === 'summary' ? connectedSummary : null)
		};
		Object.assign(connectedSubmitter, { parentElement: connectedDetails });
		Object.assign(connectedSummary, { parentElement: connectedDetails });
		const connectedForm = {
			ownerDocument: doc,
			contains: (node: unknown) => node === connectedSubmitter,
			closest: (sel: string) => (sel === 'details' ? connectedDetails : null),
			querySelector: (sel: string) =>
				sel.includes('button[type="submit"]') ? connectedSubmitter : null
		} as unknown as HTMLFormElement;

		const connectedSubmit = createSourceEditSubmit({
			sourceId: 42,
			setPending: vi.fn(),
			saveDraft: vi.fn(),
			clearDraft: vi.fn(),
			setOpen: (_id, open) => {
				connectedDetails.open = open;
			},
			announceError: vi.fn(),
			onSuccess: vi.fn()
		});
		doc.activeElement = connectedSubmitter;
		const runConnected = connectedSubmit({
			formData: new FormData(),
			formElement: connectedForm,
			submitter: connectedSubmitter as unknown as HTMLElement
		} as never);
		clearFiltersBtn.focus.mockClear();
		doc.activeElement = body;
		await (runConnected as (arg: unknown) => Promise<void>)({
			update: vi.fn().mockResolvedValue(undefined),
			result: { type: 'success', status: 200, data: { message: 'Source updated.' } }
		});
		expect(connectedSummary.focus).toHaveBeenCalledWith({ preventScroll: true });
		expect(clearFiltersBtn.focus).not.toHaveBeenCalled();
		expect(doc.activeElement).toBe(connectedSummary);
	});

	it('routes error and failure results to optional onError callback without updating page form state', async () => {
		const announceError = vi.fn();
		const onError = vi.fn();
		const onFailureData = vi.fn();
		const rollback = vi.fn();
		const update = vi.fn().mockResolvedValue(undefined);

		const submit = createPendingActionSubmit<{ message?: string; delta?: { books?: Array<{ id: number; status: string }> } }>({
			key: 'save-301',
			setPending: vi.fn(),
			startOptimistic: () => ({ rollback }),
			announceError,
			onError,
			onFailureData
		});

		const formData = new FormData();
		formData.set('id', '301');
		formData.set('status', 'saved');

		// 1. result.type === 'failure' routes to onError, invokes onFailureData, and skips page update().
		const runFailure = submit({
			formData,
			action: new URL('http://bookward.test/?/decide'),
			formElement: {} as HTMLFormElement,
			submitter: null,
			cancel: vi.fn(),
			controller: new AbortController()
		} as never);
		await (runFailure as (arg: unknown) => Promise<void>)({
			update,
			result: {
				type: 'failure',
				status: 400,
				data: { message: 'Could not update decision.' }
			}
		});
		expect(rollback).toHaveBeenCalledTimes(1);
		expect(onError).toHaveBeenCalledWith('Could not update decision.');
		expect(announceError).not.toHaveBeenCalled();
		expect(update).not.toHaveBeenCalled();
		expect(onFailureData).toHaveBeenCalledWith({
			key: 'save-301',
			data: { message: 'Could not update decision.' },
			formData
		});

		// 2. result.type === 'error' routes to onError instead of announceError.
		onError.mockClear();
		const runError = submit({
			formData,
			action: new URL('http://bookward.test/?/decide'),
			formElement: {} as HTMLFormElement,
			submitter: null,
			cancel: vi.fn(),
			controller: new AbortController()
		} as never);
		await (runError as (arg: unknown) => Promise<void>)({
			update,
			result: {
				type: 'error',
				status: 500,
				error: { message: 'Engine unreachable.' }
			}
		});
		expect(rollback).toHaveBeenCalledTimes(2);
		expect(onError).toHaveBeenCalledWith('Engine unreachable.');
		expect(announceError).not.toHaveBeenCalled();
		expect(update).not.toHaveBeenCalled();
	});
});
