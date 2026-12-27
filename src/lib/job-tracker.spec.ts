import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
	JOB_MAX_CONCURRENT_POLLS,
	JOB_MAX_CONSECUTIVE_POLL_ERRORS,
	JOB_POLL_INTERVAL_MS,
	createActionJobCoordinator,
	createEmptyJobTrackerSnapshot,
	createJobTracker,
	extractQueuedJobIds,
	formatCompletedJobNotice,
	formatFailedJobNotice,
	isUuidJobId,
	normalizeOverviewJobs,
	parseSourceJobKind,
	type JobTrackerSnapshot,
	type SettledJobRecord
} from './job-tracker';

const SYNC_UUID = '550e8400-e29b-41d4-a716-446655440000';
const REBUILD_UUID = '660e8400-e29b-41d4-a716-446655440001';
const SOURCE_UUID = '770e8400-e29b-41d4-a716-446655440002';
const SCORE_UUID = '880e8400-e29b-41d4-a716-446655440003';

describe('job-tracker', () => {
	beforeEach(() => vi.useFakeTimers());
	afterEach(() => vi.useRealTimers());

	it('extracts deduplicated job_id and job_ids payloads and validates UUIDs', () => {
		expect(isUuidJobId(SYNC_UUID)).toBe(true);
		expect(isUuidJobId('job-123')).toBe(false);
		expect(parseSourceJobKind('source:42')).toBe(42);
		expect(parseSourceJobKind('source:0')).toBeNull();
		expect(parseSourceJobKind('sync')).toBeNull();

		expect(
			extractQueuedJobIds({
				job_id: SYNC_UUID,
				job_ids: [SYNC_UUID, SOURCE_UUID]
			})
		).toEqual([SYNC_UUID, SOURCE_UUID]);

		expect(
			extractQueuedJobIds({
				job_ids: { metadata: SOURCE_UUID, read_metadata: SCORE_UUID }
			})
		).toEqual([SOURCE_UUID, SCORE_UUID]);
	});

	it('polls active UUID jobs, exposes running flags, follows score_job_id chains, and stops polling once settled', async () => {
		const states: JobTrackerSnapshot[] = [];
		const settledBatches: Array<{ completed: SettledJobRecord[]; failed: SettledJobRecord[] }> = [];
		const completionNotices: string[] = [];

		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				Response.json({
					id: SOURCE_UUID,
					kind: 'source:14',
					status: 'running',
					progress: 0.3,
					result: null,
					error: null
				})
			)
			.mockResolvedValueOnce(
				Response.json({
					id: SOURCE_UUID,
					kind: 'source:14',
					status: 'complete',
					progress: 1,
					result: { imported: 4, score_job_id: SCORE_UUID },
					error: null
				})
			)
			.mockResolvedValueOnce(
				Response.json({
					id: SCORE_UUID,
					kind: 'score',
					status: 'complete',
					progress: 1,
					result: { scored: 4 },
					error: null
				})
			);

		const tracker = createJobTracker({
			fetchImpl: fetchMock as unknown as typeof fetch,
			onStateChange: (snapshot) => states.push(snapshot),
			onSettled: (batch) => {
				settledBatches.push(batch);
			},
			onCompletionNotice: (msg) => completionNotices.push(msg)
		});

		expect(
			tracker.track({
				jobIds: [SOURCE_UUID, 'non-uuid-ignored'],
				actionKey: 'refresh-source-14',
				sourceId: 14
			})
		).toBe(1);

		expect(tracker.getState().activeCount).toBe(1);
		expect([...tracker.getState().scanningSourceIds]).toEqual([14]);

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(fetchMock).toHaveBeenCalledTimes(1);
		expect(tracker.getState().scanningSourceIds.has(14)).toBe(true);

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(fetchMock).toHaveBeenCalledTimes(2);
		// Source scan finished, follow-up score job is now active.
		expect(tracker.getState().scanningSourceIds.has(14)).toBe(false);
		expect(tracker.getState().activeCount).toBe(1);
		expect(settledBatches).toHaveLength(1);
		expect(settledBatches[0].completed[0].id).toBe(SOURCE_UUID);

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(fetchMock).toHaveBeenCalledTimes(3);
		expect(tracker.getState().activeCount).toBe(0);
		expect(settledBatches).toHaveLength(2);
		expect(settledBatches[1].completed[0].id).toBe(SCORE_UUID);
		// Background source refreshes do not spam completion notices unless announceCompletion was requested.
		expect(completionNotices).toEqual([]);

		// Advancing timers further must make zero additional HTTP calls because polling stopped.
		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS * 10);
		expect(fetchMock).toHaveBeenCalledTimes(3);
		expect(states.at(-1)?.activeCount).toBe(0);

		tracker.destroy();
	});

	it('keeps syncRunning and rebuildEmbeddingsRunning active until timed-out manual actions settle and announces completion or errors', async () => {
		const completionNotices: string[] = [];
		const failureNotices: string[] = [];

		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				Response.json({
					id: SYNC_UUID,
					kind: 'sync',
					status: 'complete',
					progress: 1,
					result: { errors: ['Feed timed out'] },
					error: null
				})
			)
			.mockResolvedValueOnce(
				Response.json({
					id: REBUILD_UUID,
					kind: 'rebuild_embeddings',
					status: 'failed',
					progress: 0.5,
					result: null,
					error: 'Embedding provider returned HTTP 503.'
				})
			);

		const tracker = createJobTracker({
			fetchImpl: fetchMock as unknown as typeof fetch,
			onCompletionNotice: (msg) => completionNotices.push(msg),
			onFailureNotice: (msg) => failureNotices.push(msg)
		});

		tracker.track({
			jobIds: [SYNC_UUID],
			actionKey: 'sync',
			announceCompletion: true
		});
		tracker.track({
			jobIds: [REBUILD_UUID],
			actionKey: 'rebuild-embeddings',
			announceCompletion: true
		});

		expect(tracker.getState().syncRunning).toBe(true);
		expect(tracker.getState().rebuildEmbeddingsRunning).toBe(true);

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);

		expect(tracker.getState().syncRunning).toBe(false);
		expect(tracker.getState().rebuildEmbeddingsRunning).toBe(false);
		expect(tracker.getState().activeCount).toBe(0);
		expect(completionNotices).toEqual([
			'Sources refreshed with 1 source needing attention.'
		]);
		expect(failureNotices).toEqual(['Embedding provider returned HTTP 503.']);

		tracker.destroy();
	});

	it('stops polling after bounded consecutive 5xx poll errors and surfaces a failure notice', async () => {
		const failureNotices: string[] = [];
		const fetchMock = vi.fn().mockImplementation(() =>
			Promise.resolve(
				Response.json(
					{ detail: "Bookward's recommendation engine is unavailable." },
					{ status: 503 }
				)
			)
		);

		const tracker = createJobTracker({
			fetchImpl: fetchMock as unknown as typeof fetch,
			onFailureNotice: (msg) => failureNotices.push(msg)
		});

		tracker.track({
			jobIds: [SYNC_UUID],
			actionKey: 'sync',
			announceCompletion: true
		});

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS * JOB_MAX_CONSECUTIVE_POLL_ERRORS);
		expect(fetchMock).toHaveBeenCalledTimes(JOB_MAX_CONSECUTIVE_POLL_ERRORS);
		expect(tracker.getState().activeCount).toBe(0);
		expect(failureNotices).toEqual(["Bookward's recommendation engine is unavailable."]);

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS * 5);
		expect(fetchMock).toHaveBeenCalledTimes(JOB_MAX_CONSECUTIVE_POLL_ERRORS);

		tracker.destroy();
	});

	it('caps concurrent job polls and skips overlapping timer ticks', async () => {
		const jobIds = Array.from(
			{ length: JOB_MAX_CONCURRENT_POLLS * 2 + 2 },
			(_, index) => `99000000-0000-4000-8000-${String(index + 1).padStart(12, '0')}`
		);
		const pendingResolvers: Array<(response: Response) => void> = [];
		let activeRequests = 0;
		let peakRequests = 0;
		const fetchMock = vi.fn(
			() =>
				new Promise<Response>((resolve) => {
					activeRequests += 1;
					peakRequests = Math.max(peakRequests, activeRequests);
					pendingResolvers.push((response) => {
						activeRequests -= 1;
						resolve(response);
					});
				})
		);
		const tracker = createJobTracker({
			fetchImpl: fetchMock as unknown as typeof fetch
		});

		tracker.track({ jobIds, actionKey: 'source-batch' });
		const pollPromise = tracker.pollNow();
		expect(fetchMock).toHaveBeenCalledTimes(JOB_MAX_CONCURRENT_POLLS);
		expect(peakRequests).toBe(JOB_MAX_CONCURRENT_POLLS);

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(fetchMock).toHaveBeenCalledTimes(JOB_MAX_CONCURRENT_POLLS);

		const settleBatch = () => {
			const resolvers = pendingResolvers.splice(0);
			for (const resolve of resolvers) {
				resolve({
					ok: true,
					status: 200,
					json: async () => ({ status: 'running', kind: 'source:14' })
				} as Response);
			}
		};
		const flushMicrotasks = async () => {
			for (let i = 0; i < 10; i += 1) await Promise.resolve();
		};

		settleBatch();
		await flushMicrotasks();
		expect(fetchMock).toHaveBeenCalledTimes(JOB_MAX_CONCURRENT_POLLS * 2);
		settleBatch();
		await flushMicrotasks();
		expect(fetchMock).toHaveBeenCalledTimes(jobIds.length);
		settleBatch();
		await pollPromise;

		expect(peakRequests).toBe(JOB_MAX_CONCURRENT_POLLS);
		expect(activeRequests).toBe(0);
		tracker.destroy();
	});

	it('formats completion and failure notices across digest, audit, and source jobs', () => {
		expect(
			formatCompletedJobNotice({
				id: SYNC_UUID,
				kind: 'digest:manual',
				actionKey: 'digest-run',
				sourceId: null,
				announceCompletion: true,
				result: { status: 'sent', items: 3 },
				error: null
			})
		).toBe('Digest sent with 3 books.');

		expect(
			formatFailedJobNotice({
				id: SOURCE_UUID,
				kind: 'source:9',
				actionKey: 'refresh-source-9',
				sourceId: 9,
				announceCompletion: false,
				result: null,
				error: null
			})
		).toBe('Source scan failed.');
	});

	it('leaves pending state on completed/cancelled/dropped jobs, guards self-referential follow-up cycles, and aborts stale polls on reset', async () => {
		const BATCH_1_UUID = '990e8400-e29b-41d4-a716-446655440004';
		const BATCH_2_UUID = 'aa0e8400-e29b-41d4-a716-446655440005';
		const DROPPED_UUID = 'bb0e8400-e29b-41d4-a716-446655440006';
		const CANCELLED_UUID = 'cc0e8400-e29b-41d4-a716-446655440007';

		let pendingClearedCount = 0;
		const completionNotices: string[] = [];
		const failureNotices: string[] = [];

		const fetchMock = vi
			.fn()
			// Batch 1 completes with remaining > 0, followup_job_id -> BATCH_2_UUID, plus self-referential job_id cycle attempt.
			.mockResolvedValueOnce(
				Response.json({
					id: BATCH_1_UUID,
					kind: 'candidate_quality',
					status: 'completed',
					result: {
						remaining: 25,
						followup_job_id: BATCH_2_UUID,
						job_id: BATCH_1_UUID
					},
					error: null
				})
			)
			// Dropped job returns 404.
			.mockResolvedValueOnce(Response.json({ detail: 'Job not found' }, { status: 404 }))
			// Cancelled job returns status: 'cancelled'.
			.mockResolvedValueOnce(
				Response.json({
					id: CANCELLED_UUID,
					kind: 'digest:manual',
					status: 'cancelled',
					result: null,
					error: null
				})
			)
			// Batch 2 completes with remaining: 0 and chains score_job_id -> SCORE_UUID.
			.mockResolvedValueOnce(
				Response.json({
					id: BATCH_2_UUID,
					kind: 'candidate_quality',
					status: 'done',
					result: {
						remaining: 0,
						followup_job_id: BATCH_1_UUID,
						score_job_id: SCORE_UUID
					},
					error: null
				})
			)
			// Chained score job finishes via finished_at fallback.
			.mockResolvedValueOnce(
				Response.json({
					id: SCORE_UUID,
					kind: 'score',
					status: 'unknown_terminal',
					finished_at: '2026-12-02T12:00:00Z',
					result: { scored: 12 },
					error: null
				})
			);

		const tracker = createJobTracker({
			fetchImpl: fetchMock as unknown as typeof fetch,
			onCompletionNotice: (msg) => completionNotices.push(msg),
			onFailureNotice: (msg) => failureNotices.push(msg),
			onPendingCleared: () => {
				pendingClearedCount += 1;
			}
		});

		tracker.track({
			jobIds: [BATCH_1_UUID],
			actionKey: 'catalog-audit-full',
			announceCompletion: true
		});
		tracker.track({
			jobIds: [DROPPED_UUID],
			actionKey: 'digest-retry',
			announceCompletion: true
		});
		tracker.track({
			jobIds: [CANCELLED_UUID],
			actionKey: 'digest-run',
			announceCompletion: true
		});

		expect(tracker.getState().catalogAuditRunning).toBe(true);
		expect(tracker.getState().digestRunning).toBe(true);
		expect(tracker.getState().pendingNoticeCount).toBe(3);
		expect(tracker.getState().pendingActionKeys.has('catalog-audit-full')).toBe(true);
		expect(tracker.getState().pendingActionKeys.has('digest-retry')).toBe(true);

		// Poll 1: BATCH_1 chains to BATCH_2 (keeping pendingNoticeCount = 1), DROPPED_UUID drops, CANCELLED_UUID fails.
		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(tracker.getState().pendingActionKeys.has('digest-retry')).toBe(false);
		expect(tracker.getState().pendingActionKeys.has('digest-run')).toBe(false);
		expect(tracker.getState().pendingActionKeys.has('catalog-audit-full')).toBe(true);
		expect(tracker.getState().pendingNoticeCount).toBe(1);
		expect(failureNotices).toEqual(['Digest could not be delivered.']);

		// Poll 2: BATCH_2 completes (remaining: 0), emits audit completion notice, and chains SCORE_UUID with announceCompletion: false.
		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(completionNotices).toEqual(['Catalog audit complete and recommendations queued for refresh.']);
		expect(tracker.getState().pendingNoticeCount).toBe(0);
		expect(tracker.getState().catalogAuditRunning).toBe(false);
		expect(tracker.getState().scoringActive).toBe(true);
		expect(tracker.hasJob(BATCH_1_UUID)).toBe(false);

		// Poll 3: SCORE_UUID completes cleanly.
		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(tracker.getState().activeCount).toBe(0);
		expect(tracker.getState().scoringActive).toBe(false);

		// Now verify a standalone dropped pending job triggers onPendingCleared so "In progress" never sticks.
		fetchMock.mockResolvedValueOnce(Response.json({ detail: 'Gone' }, { status: 404 }));
		tracker.track({
			jobIds: [DROPPED_UUID],
			actionKey: 'sync',
			announceCompletion: true
		});
		expect(tracker.getState().pendingNoticeCount).toBe(1);
		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(tracker.getState().pendingNoticeCount).toBe(0);
		expect(tracker.getState().syncRunning).toBe(false);
		expect(pendingClearedCount).toBe(1);

		// Verify reset() aborts in-flight poll requests so stale responses cannot settle after profile switch.
		let resolveSlowPoll: ((res: Response) => void) | null = null;
		fetchMock.mockImplementationOnce(
			() =>
				new Promise<Response>((resolve) => {
					resolveSlowPoll = resolve;
				})
		);
		tracker.track({
			jobIds: [SYNC_UUID],
			actionKey: 'sync',
			announceCompletion: true
		});
		const pollPromise = tracker.pollNow();
		tracker.reset();
		expect(tracker.getState().activeCount).toBe(0);
		resolveSlowPoll!(
			Response.json({
				id: SYNC_UUID,
				kind: 'sync',
				status: 'complete',
				result: {},
				error: null
			})
		);
		await pollPromise;
		expect(completionNotices).toHaveLength(1);

		tracker.destroy();
	});

	it('reloads after a Librarr delivery check only when an outcome changed', async () => {
		let refreshes = 0;
		const coordinator = createActionJobCoordinator({
			getActiveView: () => 'discover',
			getTrackerState: () => createEmptyJobTrackerSnapshot(),
			applyDelta: () => {},
			refreshDiscoverWorkspace: async () => {
				refreshes += 1;
			}
		});
		const settle = (updated: number) =>
			coordinator.handleSettledBatch({
				completed: [
					{
						id: SYNC_UUID,
						kind: 'librarr_deliveries',
						actionKey: 'passive',
						sourceId: null,
						announceCompletion: false,
						trackedSeq: 0,
						result: { checked: 1, updated },
						error: null
					}
				],
				failed: [],
				dropped: []
			});

		await settle(0);
		expect(refreshes).toBe(0);
		await settle(1);
		expect(refreshes).toBe(1);
	});

	it('reuses #441 deltas without Discover reloads and fences stale or cross-view completions', async () => {
		const { createActionJobCoordinator, createEmptyJobTrackerSnapshot } = await import(
			'./job-tracker'
		);

		let activeView: 'discover' | 'sources' | 'settings' | 'decisions' | 'saved' = 'settings';
		let trackerState = createEmptyJobTrackerSnapshot();
		const appliedDeltas: unknown[] = [];
		const discoverRefreshes: Array<{ resetPagination: boolean; refreshDecisions: boolean }> = [];
		let historyReloads = 0;

		const coordinator = createActionJobCoordinator({
			getActiveView: () => activeView,
			getTrackerState: () => trackerState,
			applyDelta: (delta) => appliedDeltas.push(delta),
			refreshDiscoverWorkspace: async (opts) => {
				discoverRefreshes.push(opts);
			},
			reloadReadingHistoryItems: () => {
				historyReloads += 1;
			}
		});

		// 1. Digest and intermediate catalog-audit batches apply #441 deltas with zero Discover refreshes.
		const digestJobSeq = coordinator.recordAction('digest-run');
		await coordinator.handleSettledBatch({
			completed: [
				{
					id: SYNC_UUID,
					kind: 'digest:manual',
					actionKey: 'digest-run',
					sourceId: null,
					announceCompletion: true,
					trackedSeq: digestJobSeq,
					result: { status: 'sent', items: 2, digest: { enabled: true, last_sent_at: '2026-12-02' } },
					error: null
				},
				{
					id: REBUILD_UUID,
					kind: 'candidate_quality',
					actionKey: 'catalog-audit-incremental',
					sourceId: null,
					announceCompletion: true,
					trackedSeq: digestJobSeq,
					result: {
						remaining: 40,
						followup_job_id: SCORE_UUID,
						quality_summary: {
							statuses: [{ quality_status: 'accepted', count: 10 }],
							identifiers: { total: 10, with_isbn13: 8, with_catalog_match: 9 },
							flags: {},
							version: 'v1',
							audit: { status: 'running', active: true, mode: 'incremental', remaining: 40, progress: 0.5 }
						}
					},
					error: null
				},
				{
					id: SOURCE_UUID,
					kind: 'read_work_identities',
					actionKey: 'history-rating',
					sourceId: null,
					announceCompletion: false,
					trackedSeq: digestJobSeq,
					result: { updated: 3, remaining: 0 },
					error: null
				}
			],
			failed: [],
			dropped: []
		});

		expect(discoverRefreshes).toEqual([]);
		expect(historyReloads).toBe(1);
		expect(appliedDeltas).toHaveLength(2);

		// 2. Stale digest job finishing after a newer digest-settings save must NOT overwrite profile.digest.
		coordinator.recordAction('digest-settings');
		await coordinator.handleSettledBatch({
			completed: [
				{
					id: SYNC_UUID,
					kind: 'digest:test:discord',
					actionKey: 'digest-test-discord',
					sourceId: null,
					announceCompletion: true,
					trackedSeq: digestJobSeq,
					result: { status: 'sent', digest: { enabled: false, stale: true } },
					error: null
				}
			],
			failed: [],
			dropped: []
		});
		expect(appliedDeltas).toHaveLength(2);

		// 3. Stale source:<id> scan finishing after user disabled source #5 must NOT overwrite enabled: 0,
		//    and cross-view completion on 'sources' defers Discover refresh until user returns to 'discover'.
		activeView = 'sources';
		const scanSeq = coordinator.recordAction('refresh-source-5', { sourceId: 5 });
		// User disables source #5 while scan is in-flight:
		coordinator.recordAction('toggle-source-5', { sourceId: 5 });

		await coordinator.handleSettledBatch({
			completed: [
				{
					id: SOURCE_UUID,
					kind: 'source:5',
					actionKey: 'refresh-source-5',
					sourceId: 5,
					announceCompletion: false,
					trackedSeq: scanSeq,
					result: {
						collected: 6,
						scored: 6,
						source_id: 5,
						source: {
							id: 5,
							name: 'Stale Feed',
							url: 'https://books.example/feed.xml',
							enabled: 1,
							kind: 'web',
							is_default: 0,
							lifecycle: 'permanent',
							last_status: 'ok:6',
							last_scanned_at: '2026-12-02T12:00:00Z'
						}
					},
					error: null
				}
			],
			failed: [],
			dropped: []
		});

		// Source #5 delta was skipped (stale), and Discover refresh was deferred (cross-view on 'sources')!
		expect(appliedDeltas).toHaveLength(2);
		expect(discoverRefreshes).toEqual([]);
		expect(coordinator.hasPendingDiscoverRefresh()).toBe(true);

		// Navigating back to 'discover' flushes the deferred refresh once.
		activeView = 'discover';
		await coordinator.flushDiscoverRefresh();
		expect(discoverRefreshes).toEqual([{ resetPagination: false, refreshDecisions: true }]);
		expect(coordinator.hasPendingDiscoverRefresh()).toBe(false);

		// 4. Rapid consecutive rating mutations (#410 fence): older score job finishing while a newer
		//    rating PUT request is still in-flight defers refresh until the newer mutation finishes.
		activeView = 'discover';
		const firstFence = coordinator.beginScoreMutation('history-rating');
		firstFence.finish();
		const secondFence = coordinator.beginScoreMutation('history-rating');

		// First score job settles while second PUT /api/reading-history/[id] is still in-flight:
		await coordinator.handleSettledBatch({
			completed: [
				{
					id: SCORE_UUID,
					kind: 'score',
					actionKey: 'history-rating',
					sourceId: null,
					announceCompletion: false,
					trackedSeq: firstFence.seq,
					result: { scored: 20 },
					error: null
				}
			],
			failed: [],
			dropped: []
		});

		// Must NOT refresh Discover yet while secondFence is in-flight!
		expect(discoverRefreshes).toHaveLength(1);
		expect(coordinator.hasPendingDiscoverRefresh()).toBe(true);

		// Second PUT queues a second score job (scoringActive = true), then finishes HTTP PUT:
		trackerState = { ...createEmptyJobTrackerSnapshot(), activeCount: 1, scoringActive: true };
		secondFence.finish();
		// Still deferred while second score job is actively running!
		expect(discoverRefreshes).toHaveLength(1);

		// Second score job settles -> flushes once with resetPagination: true!
		trackerState = createEmptyJobTrackerSnapshot();
		await coordinator.handleSettledBatch({
			completed: [
				{
					id: REBUILD_UUID,
					kind: 'score',
					actionKey: 'history-rating',
					sourceId: null,
					announceCompletion: false,
					trackedSeq: secondFence.seq,
					result: { scored: 20 },
					error: null
				}
			],
			failed: [],
			dropped: []
		});
		expect(discoverRefreshes).toHaveLength(2);
		expect(discoverRefreshes[1]).toEqual({ resetPagination: true, refreshDecisions: false });
		expect(coordinator.hasPendingDiscoverRefresh()).toBe(false);
	});

	it('normalizes overviewJobs snapshots, skips re-tracking settled passive jobs, upgrades generic form kinds, and clears active catalog audits on dropped or summary-less completions', async () => {
		expect(
			normalizeOverviewJobs({
				active: true,
				source_ids: [7, 7, -1],
				sync: false,
				score: true,
				job_ids: [SOURCE_UUID, 'not-a-uuid'],
				entries: [
					{ id: SOURCE_UUID, kind: 'source:7' },
					{ id: SCORE_UUID, kind: 'score' }
				]
			})
		).toEqual({
			active: true,
			source_ids: [7],
			sync: false,
			score: true,
			job_ids: [SOURCE_UUID, SCORE_UUID],
			entries: [
				{ id: SOURCE_UUID, kind: 'source:7' },
				{ id: SCORE_UUID, kind: 'score' }
			]
		});

		const fetchMock = vi.fn().mockImplementation(
			async () =>
				new Response(JSON.stringify({ id: SOURCE_UUID, kind: 'candidate_quality', status: 'complete' }), {
					status: 200,
					headers: { 'content-type': 'application/json' }
				})
		);
		const tracker = createJobTracker({ fetchImpl: fetchMock as unknown as typeof fetch });

		// Track first as generic 'form', then upgrade to 'toggle-source-9' with kindHint 'score':
		tracker.track({ jobIds: [SCORE_UUID], actionKey: 'form', sourceId: 9 });
		expect(tracker.getState().scanningSourceIds.has(9)).toBe(true);
		tracker.track({ jobIds: [SCORE_UUID], actionKey: 'toggle-source-9', kindHint: 'score' });
		expect(tracker.getState().scanningSourceIds.has(9)).toBe(false);
		expect(tracker.getState().scoringActive).toBe(true);

		tracker.track({
			jobIds: [SOURCE_UUID],
			actionKey: 'catalog-audit-incremental',
			kindHint: 'candidate_quality',
			skipIfSettled: true
		});
		await tracker.pollNow();
		expect(tracker.hasSettled(SOURCE_UUID)).toBe(true);

		// Passive hydration with skipIfSettled must not re-add an already-settled UUID:
		expect(
			tracker.track({
				jobIds: [SOURCE_UUID],
				actionKey: 'passive',
				kindHint: 'candidate_quality',
				skipIfSettled: true
			})
		).toBe(0);
		tracker.destroy();

		const { createActionJobCoordinator, createEmptyJobTrackerSnapshot } = await import('./job-tracker');
		const deltas: unknown[] = [];
		const coordinator = createActionJobCoordinator({
			getActiveView: () => 'settings',
			getTrackerState: () => createEmptyJobTrackerSnapshot(),
			applyDelta: (delta) => deltas.push(delta),
			refreshDiscoverWorkspace: async () => {}
		});

		await coordinator.handleSettledBatch({
			completed: [
				{
					id: SOURCE_UUID,
					kind: 'candidate_quality',
					actionKey: 'catalog-audit-incremental',
					sourceId: null,
					announceCompletion: false,
					trackedSeq: 1,
					result: { remaining: 0, audited: 3, accepted: 3 },
					error: null
				}
			],
			failed: [],
			dropped: [
				{
					id: REBUILD_UUID,
					kind: 'candidate_quality',
					actionKey: 'catalog-audit-full',
					sourceId: null,
					announceCompletion: false,
					trackedSeq: 1,
					result: null,
					error: null
				}
			]
		});

		expect(deltas).toEqual([
			{ catalogAuditPatch: { status: 'complete', active: false, job_id: null } },
			{ catalogAuditPatch: { status: 'idle', active: false, job_id: null } }
		]);
	});

	it('skips out-of-order stale score completions and suppresses superseded score failure notices while surfacing latest failures', async () => {
		const { createActionJobCoordinator, createEmptyJobTrackerSnapshot } = await import(
			'./job-tracker'
		);

		const discoverRefreshes: Array<{ resetPagination: boolean; refreshDecisions: boolean }> = [];
		let scoreInvalidations = 0;

		const coordinator = createActionJobCoordinator({
			getActiveView: () => 'discover',
			getTrackerState: () => createEmptyJobTrackerSnapshot(),
			applyDelta: () => {},
			refreshDiscoverWorkspace: async (opts) => {
				discoverRefreshes.push(opts);
			},
			invalidateReadingHistoryScores: () => {
				scoreInvalidations += 1;
			}
		});

		const firstFence = coordinator.beginScoreMutation('history-rating');
		firstFence.finish();
		const secondFence = coordinator.beginScoreMutation('history-date');
		secondFence.finish();

		// Newer score job (seq = secondFence.seq) settles and flushes first:
		await coordinator.handleSettledBatch({
			completed: [
				{
					id: REBUILD_UUID,
					kind: 'score',
					actionKey: 'history-date',
					sourceId: null,
					announceCompletion: false,
					trackedSeq: secondFence.seq,
					result: { scored: 18 },
					error: null
				}
			],
			failed: [],
			dropped: []
		});
		expect(discoverRefreshes).toEqual([{ resetPagination: true, refreshDecisions: false }]);
		expect(scoreInvalidations).toBe(1);

		// Older score job (seq = firstFence.seq) arriving out of order after secondFence flushed
		// must NOT trigger a redundant Discover refresh, pagination reset, or score invalidation:
		await coordinator.handleSettledBatch({
			completed: [
				{
					id: SCORE_UUID,
					kind: 'score',
					actionKey: 'history-rating',
					sourceId: null,
					announceCompletion: false,
					trackedSeq: firstFence.seq,
					result: { scored: 18 },
					error: null
				}
			],
			failed: [],
			dropped: []
		});
		expect(discoverRefreshes).toHaveLength(1);
		expect(scoreInvalidations).toBe(1);
		expect(coordinator.hasPendingDiscoverRefresh()).toBe(false);

		// Superseded score failure is suppressed, whereas the latest score failure and non-score failures still surface:
		expect(
			coordinator.isSupersededScoreFailure({
				id: SCORE_UUID,
				kind: 'score',
				actionKey: 'history-rating',
				sourceId: null,
				announceCompletion: false,
				trackedSeq: firstFence.seq,
				result: null,
				error: 'Worker restarted'
			})
		).toBe(true);
		expect(
			coordinator.isSupersededScoreFailure({
				id: REBUILD_UUID,
				kind: 'score',
				actionKey: 'history-date',
				sourceId: null,
				announceCompletion: false,
				trackedSeq: secondFence.seq,
				result: null,
				error: 'Scoring failed'
			})
		).toBe(false);
		expect(
			coordinator.isSupersededScoreFailure({
				id: SYNC_UUID,
				kind: 'sync',
				actionKey: 'sync',
				sourceId: null,
				announceCompletion: true,
				trackedSeq: firstFence.seq,
				result: null,
				error: 'Feed error'
			})
		).toBe(false);
	});

	it('tracks history-delete score jobs with pagination reset and polls active score jobs before Discover pagination', async () => {
		const { createActionJobCoordinator } = await import('./job-tracker');

		const discoverRefreshes: Array<{ resetPagination: boolean; refreshDecisions: boolean }> = [];
		let scoreInvalidations = 0;

		const fetchMock = vi.fn().mockResolvedValueOnce(
			Response.json({
				id: SCORE_UUID,
				kind: 'score',
				status: 'complete',
				progress: 1,
				result: { scored: 12 },
				error: null
			})
		);

		let coordinator!: ReturnType<typeof createActionJobCoordinator>;
		const tracker = createJobTracker({
			fetchImpl: fetchMock as unknown as typeof fetch,
			onSettled: async (batch) => {
				await coordinator.handleSettledBatch(batch);
			}
		});

		coordinator = createActionJobCoordinator({
			getActiveView: () => 'discover',
			getTrackerState: () => tracker.getState(),
			pollActiveJobs: () => tracker.pollNow(),
			applyDelta: () => {},
			refreshDiscoverWorkspace: async (opts) => {
				discoverRefreshes.push(opts);
			},
			invalidateReadingHistoryScores: () => {
				scoreInvalidations += 1;
			}
		});

		const deleteFence = coordinator.beginScoreMutation('history-delete');
		tracker.track({
			jobIds: [SCORE_UUID],
			actionKey: 'history-delete',
			trackedSeq: deleteFence.seq
		});
		deleteFence.finish();

		expect(tracker.getState().scoringActive).toBe(true);
		expect(fetchMock).toHaveBeenCalledTimes(0);

		// Paginating on Discover while a score job is active polls tracker immediately and flushes before loading stale offsets:
		const flushed = await coordinator.flushBeforeDiscoverPagination();
		expect(flushed).toBe(true);
		expect(fetchMock).toHaveBeenCalledTimes(1);
		expect(tracker.getState().scoringActive).toBe(false);
		expect(discoverRefreshes).toEqual([{ resetPagination: true, refreshDecisions: false }]);
		expect(scoreInvalidations).toBe(1);

		// If an earlier job settles while a follow-up mutation HTTP request is in flight and that request fails without queueing a job,
		// finishing the fence flushes the deferred Discover refresh cleanly:
		const firstEditFence = coordinator.beginScoreMutation('history-rating');
		firstEditFence.finish();
		const failedFollowupFence = coordinator.beginScoreMutation('history-rating');
		await coordinator.handleSettledBatch({
			completed: [
				{
					id: REBUILD_UUID,
					kind: 'score',
					actionKey: 'history-rating',
					sourceId: null,
					announceCompletion: false,
					trackedSeq: firstEditFence.seq,
					result: { scored: 12 },
					error: null
				}
			],
			failed: [],
			dropped: []
		});
		expect(discoverRefreshes).toHaveLength(1);
		expect(coordinator.hasPendingDiscoverRefresh()).toBe(true);

		failedFollowupFence.finish();
		await Promise.resolve();
		await Promise.resolve();
		expect(discoverRefreshes).toHaveLength(2);
		expect(coordinator.hasPendingDiscoverRefresh()).toBe(false);

		tracker.destroy();
	});

	it('suppresses intermediate completion notices across chained sync and rebuild_embeddings continuations and honors cycle guards', async () => {
		const SYNC_1_UUID = '71111111-1111-4111-8111-111111111111';
		const SYNC_2_UUID = '72222222-2222-4222-8222-222222222222';
		const REBUILD_1_UUID = '73333333-3333-4333-8333-333333333333';
		const REBUILD_2_UUID = '74444444-4444-4444-8444-444444444444';

		const notices: string[] = [];
		let pendingClearedCount = 0;

		const responses = new Map<string, Record<string, unknown>>([
			[
				SYNC_1_UUID,
				{
					id: SYNC_1_UUID,
					kind: 'sync',
					status: 'complete',
					result: { collected: 2, followup_job_id: SYNC_2_UUID }
				}
			],
			[
				SYNC_2_UUID,
				{
					id: SYNC_2_UUID,
					kind: 'sync',
					status: 'complete',
					result: { collected: 5, errors: [] }
				}
			],
			[
				REBUILD_1_UUID,
				{
					id: REBUILD_1_UUID,
					kind: 'rebuild_embeddings',
					status: 'complete',
					result: { embeddings: 10, followup_job_id: REBUILD_2_UUID }
				}
			],
			[
				REBUILD_2_UUID,
				{
					id: REBUILD_2_UUID,
					kind: 'rebuild_embeddings',
					status: 'complete',
					// Self-referential cycle back to REBUILD_1_UUID should be rejected by settledIds and still emit the final notice:
					result: { embeddings: 12, followup_job_id: REBUILD_1_UUID }
				}
			]
		]);

		const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
			const url = String(input);
			const jobId = url.split('/').pop() ?? '';
			const payload = responses.get(jobId);
			if (!payload) {
				return new Response(JSON.stringify({ detail: 'Not found' }), { status: 404 });
			}
			return new Response(JSON.stringify(payload), {
				status: 200,
				headers: { 'content-type': 'application/json' }
			});
		});

		const tracker = createJobTracker({
			fetchImpl: fetchMock as unknown as typeof fetch,
			onCompletionNotice: (notice) => {
				notices.push(notice);
			},
			onPendingCleared: () => {
				pendingClearedCount += 1;
			}
		});

		tracker.track({
			jobIds: [SYNC_1_UUID],
			actionKey: 'sync',
			kindHint: 'sync',
			announceCompletion: true
		});
		await tracker.pollNow();
		expect(notices).toEqual([]);
		expect(pendingClearedCount).toBe(0);
		expect(tracker.getState().syncRunning).toBe(true);
		expect(tracker.getState().pendingNoticeCount).toBe(1);

		await tracker.pollNow();
		expect(notices).toEqual(['Sources scanned and recommendations refreshed.']);
		expect(tracker.getState().syncRunning).toBe(false);
		expect(tracker.getState().pendingNoticeCount).toBe(0);

		tracker.track({
			jobIds: [REBUILD_1_UUID],
			actionKey: 'rebuild-embeddings',
			kindHint: 'rebuild_embeddings',
			announceCompletion: true
		});
		await tracker.pollNow();
		expect(notices).toEqual(['Sources scanned and recommendations refreshed.']);
		expect(tracker.getState().scoringActive).toBe(true);

		await tracker.pollNow();
		expect(notices).toEqual([
			'Sources scanned and recommendations refreshed.',
			'Embeddings rebuilt and recommendations refreshed.'
		]);
		expect(tracker.getState().scoringActive).toBe(false);
		expect(pendingClearedCount).toBe(0);
	});
	it('chains superseded and coalesced rebuild_embeddings and score follow-ups without premature notices or Discover resets, and announces multi-batch recovery once', async () => {
		const SUPERSEDED_REBUILD_UUID = '10000000-0000-4000-8000-000000000001';
		const REPLACEMENT_REBUILD_UUID = '10000000-0000-4000-8000-000000000002';
		const COALESCED_SCORE_UUID = '10000000-0000-4000-8000-000000000003';
		const REPLACEMENT_SCORE_UUID = '10000000-0000-4000-8000-000000000004';
		const RECOVERY_B1_UUID = '10000000-0000-4000-8000-000000000005';
		const RECOVERY_B2_UUID = '10000000-0000-4000-8000-000000000006';
		const RECOVERY_SCORE_UUID = '10000000-0000-4000-8000-000000000007';

		const completionNotices: string[] = [];
		const discoverRefreshes: Array<{ resetPagination: boolean; refreshDecisions: boolean }> = [];
		let scoreInvalidations = 0;

		const fetchMock = vi
			.fn()
			// 1) Superseded rebuild_embeddings hands off to REPLACEMENT_REBUILD_UUID
			.mockResolvedValueOnce(
				Response.json({
					id: SUPERSEDED_REBUILD_UUID,
					kind: 'rebuild_embeddings',
					status: 'complete',
					result: {
						embeddings: 0,
						scored: 0,
						skipped: 'superseded_embedding_target',
						followup_job_id: REPLACEMENT_REBUILD_UUID
					},
					error: null
				})
			)
			// 2) Replacement rebuild completes cleanly
			.mockResolvedValueOnce(
				Response.json({
					id: REPLACEMENT_REBUILD_UUID,
					kind: 'rebuild_embeddings',
					status: 'complete',
					result: { embeddings: 12, scored: 6 },
					error: null
				})
			)
			// 3) Coalesced score job hands off to REPLACEMENT_SCORE_UUID
			.mockResolvedValueOnce(
				Response.json({
					id: COALESCED_SCORE_UUID,
					kind: 'score',
					status: 'complete',
					result: {
						scored: 0,
						digest_job_id: null,
						skipped: 'superseded_by_queued_job',
						followup_job_id: REPLACEMENT_SCORE_UUID
					},
					error: null
				})
			)
			// 4) Replacement score job completes cleanly
			.mockResolvedValueOnce(
				Response.json({
					id: REPLACEMENT_SCORE_UUID,
					kind: 'score',
					status: 'complete',
					result: { scored: 6, digest_job_id: null },
					error: null
				})
			)
			// 5) Multi-batch candidate_quality_recovery: batch 1 -> batch 2 + score
			.mockResolvedValueOnce(
				Response.json({
					id: RECOVERY_B1_UUID,
					kind: 'candidate_quality_recovery',
					status: 'complete',
					result: {
						audited: 50,
						remaining: 25,
						status_changed: 50,
						followup_job_id: RECOVERY_B2_UUID,
						score_job_id: RECOVERY_SCORE_UUID
					},
					error: null
				})
			)
			// 6) Batch 2 + batch 1 score complete
			.mockResolvedValueOnce(
				Response.json({
					id: RECOVERY_B2_UUID,
					kind: 'candidate_quality_recovery',
					status: 'complete',
					result: {
						audited: 25,
						remaining: 0,
						status_changed: 25,
						scored: 75,
						followup_job_id: null,
						score_job_id: null
					},
					error: null
				})
			)
			.mockResolvedValueOnce(
				Response.json({
					id: RECOVERY_SCORE_UUID,
					kind: 'score',
					status: 'complete',
					result: { scored: 50, digest_job_id: null },
					error: null
				})
			);

		let coordinator!: ReturnType<typeof createActionJobCoordinator>;
		const tracker = createJobTracker({
			fetchImpl: fetchMock as unknown as typeof fetch,
			onCompletionNotice: (msg) => completionNotices.push(msg),
			onSettled: async (batch) => {
				await coordinator.handleSettledBatch(batch);
			}
		});
		coordinator = createActionJobCoordinator({
			getActiveView: () => 'discover',
			getTrackerState: () => tracker.getState(),
			pollActiveJobs: () => tracker.pollNow(),
			applyDelta: () => {},
			refreshDiscoverWorkspace: async (opts: {
				resetPagination: boolean;
				refreshDecisions: boolean;
			}) => {
				discoverRefreshes.push(opts);
			},
			invalidateReadingHistoryScores: () => {
				scoreInvalidations += 1;
			}
		});

		// Superseded rebuild_embeddings: holds scoringActive & rebuildEmbeddingsRunning, emits 0 notices/refreshes until replacement finishes
		tracker.track({
			jobIds: [SUPERSEDED_REBUILD_UUID],
			actionKey: 'rebuild-embeddings',
			announceCompletion: true
		});
		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(completionNotices).toEqual([]);
		expect(discoverRefreshes).toEqual([]);
		expect(scoreInvalidations).toBe(0);
		expect(tracker.getState().rebuildEmbeddingsRunning).toBe(true);
		expect(tracker.getState().scoringActive).toBe(true);

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(completionNotices).toEqual(['Embeddings rebuilt and recommendations refreshed.']);
		expect(discoverRefreshes).toEqual([{ resetPagination: true, refreshDecisions: false }]);
		expect(scoreInvalidations).toBe(1);
		expect(tracker.getState().rebuildEmbeddingsRunning).toBe(false);
		expect(tracker.getState().scoringActive).toBe(false);

		// Coalesced score job: suppresses premature pagination reset while replacement is active
		const fence = coordinator.beginScoreMutation('history-delete');
		tracker.track({
			jobIds: [COALESCED_SCORE_UUID],
			actionKey: 'history-delete',
			trackedSeq: fence.seq
		});
		fence.finish();

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(discoverRefreshes).toHaveLength(1);
		expect(tracker.getState().scoringActive).toBe(true);

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(tracker.getState().scoringActive).toBe(false);
		expect(discoverRefreshes).toEqual([
			{ resetPagination: true, refreshDecisions: false },
			{ resetPagination: true, refreshDecisions: false }
		]);

		// Multi-batch candidate_quality_recovery: announces completion once after batch 2
		tracker.track({
			jobIds: [RECOVERY_B1_UUID],
			actionKey: 'catalog-audit-retry',
			kindHint: 'candidate_quality_recovery',
			announceCompletion: true
		});
		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(completionNotices).toEqual(['Embeddings rebuilt and recommendations refreshed.']);
		expect(tracker.getState().catalogAuditRunning).toBe(true);

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(completionNotices).toEqual([
			'Embeddings rebuilt and recommendations refreshed.',
			'Catalog audit complete and recommendations queued for refresh.'
		]);
		expect(tracker.getState().catalogAuditRunning).toBe(false);
		expect(tracker.getState().scoringActive).toBe(false);

		tracker.destroy();
	});


	it('chains quality_job_id and metadata_job_id across >4 batches, updates SourcesView in place via sourceUpsert without Discover reloads, and drops stale source records', async () => {
		const { createActionJobCoordinator } = await import('./job-tracker');

		const QUALITY_BATCH_UUIDS = Array.from(
			{ length: 6 },
			(_, idx) => `11111111-2222-4333-8444-${String(idx + 1).padStart(12, '0')}`
		);
		const META_BATCH_1_UUID = '22222222-3333-4444-8555-000000000001';
		const META_BATCH_2_UUID = '22222222-3333-4444-8555-000000000002';
		const FINAL_SCORE_UUID = '33333333-4444-4555-8666-000000000001';

		let activeView: 'discover' | 'sources' | 'settings' | 'decisions' | 'saved' = 'sources';
		const appliedDeltas: Array<Record<string, unknown>> = [];
		const discoverRefreshes: Array<{ resetPagination: boolean; refreshDecisions: boolean }> = [];

		const fetchMock = vi
			.fn()
			// 1. Initial source:21 scan returns ok:60, chains quality_job_id -> QUALITY_BATCH_UUIDS[0]
			.mockResolvedValueOnce(
				Response.json({
					id: SOURCE_UUID,
					kind: 'source:21',
					status: 'complete',
					result: {
						collected: 60,
						scored: 50,
						source_id: 21,
						source: {
							id: 21,
							name: 'Large Sci-Fi Feed',
							url: 'https://books.example/scifi.xml',
							enabled: 1,
							kind: 'web',
							is_default: 0,
							lifecycle: 'permanent',
							last_status: 'ok:60',
							last_scanned_at: '2026-12-06T00:00:00Z'
						},
						sources: [],
						quality_job_id: QUALITY_BATCH_UUIDS[0]
					},
					error: null
				})
			);

		// 2. Six candidate_quality_recovery batches (> MAX_FOLLOWUP_DEPTH = 4) chained via followup_job_id;
		//    final recovery batch chains metadata_job_id -> META_BATCH_1_UUID and updates source #22 to unverified:0.
		for (let i = 0; i < QUALITY_BATCH_UUIDS.length; i += 1) {
			const isLast = i === QUALITY_BATCH_UUIDS.length - 1;
			fetchMock.mockResolvedValueOnce(
				Response.json({
					id: QUALITY_BATCH_UUIDS[i],
					kind: 'candidate_quality_recovery',
					status: 'complete',
					result: {
						audited: 10,
						followup_deferred: false,
						followup_job_id: isLast ? null : QUALITY_BATCH_UUIDS[i + 1],
						metadata_job_id: isLast ? META_BATCH_1_UUID : null,
						sources: isLast
							? [
									{
										id: 22,
										name: 'Unverified Blog',
										url: 'https://books.example/blog.xml',
										enabled: 1,
										kind: 'web',
										is_default: 0,
										lifecycle: 'permanent',
										last_status: 'unverified:0',
										last_scanned_at: '2026-12-06T00:00:00Z'
									}
								]
							: []
					},
					error: null
				})
			);
		}

		// 3. Two metadata batches: batch 1 chains followup_job_id -> META_BATCH_2_UUID;
		//    batch 2 transitions source #21 to filtered:0, includes stale source #23, and chains score_job_id.
		fetchMock
			.mockResolvedValueOnce(
				Response.json({
					id: META_BATCH_1_UUID,
					kind: 'metadata',
					status: 'complete',
					result: {
						metadata: 10,
						remaining: 5,
						followup_job_id: META_BATCH_2_UUID,
						score_job_id: null,
						sources: []
					},
					error: null
				})
			)
			.mockResolvedValueOnce(
				Response.json({
					id: META_BATCH_2_UUID,
					kind: 'metadata',
					status: 'complete',
					result: {
						metadata: 5,
						remaining: 0,
						followup_job_id: null,
						score_job_id: FINAL_SCORE_UUID,
						sources: [
							{
								id: 21,
								name: 'Large Sci-Fi Feed',
								url: 'https://books.example/scifi.xml',
								enabled: 1,
								kind: 'web',
								is_default: 0,
								lifecycle: 'permanent',
								last_status: 'filtered:0',
								last_scanned_at: '2026-12-06T00:00:00Z'
							},
							{
								id: 23,
								name: 'Edited Newer Source',
								url: 'https://books.example/stale.xml',
								enabled: 1,
								kind: 'web',
								is_default: 0,
								lifecycle: 'permanent',
								last_status: 'filtered:0',
								last_scanned_at: '2026-12-06T00:00:00Z'
							}
						]
					},
					error: null
				})
			)
			.mockResolvedValueOnce(
				Response.json({
					id: FINAL_SCORE_UUID,
					kind: 'score',
					status: 'complete',
					result: { scored: 40 },
					error: null
				})
			);

		let coordinator!: ReturnType<typeof createActionJobCoordinator>;
		const tracker = createJobTracker({
			fetchImpl: fetchMock as unknown as typeof fetch,
			onSettled: async (batch) => {
				await coordinator.handleSettledBatch(batch);
			}
		});

		coordinator = createActionJobCoordinator({
			getActiveView: () => activeView,
			getTrackerState: () => tracker.getState(),
			applyDelta: (delta) => appliedDeltas.push(delta as Record<string, unknown>),
			refreshDiscoverWorkspace: async (opts) => {
				discoverRefreshes.push(opts);
			}
		});

		const initialSeq = coordinator.recordAction('refresh-source-21', { sourceId: 21 });
		tracker.track({
			jobIds: [SOURCE_UUID],
			actionKey: 'refresh-source-21',
			sourceId: 21,
			trackedSeq: initialSeq
		});

		// Simulate a newer user edit on source #23 while the background chain is running:
		coordinator.recordAction('update-source-23', { sourceId: 23 });

		// Advance through all 10 chained jobs (1 source + 6 quality recovery + 2 metadata + 1 score):
		for (let step = 0; step < 10; step += 1) {
			await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		}

		expect(fetchMock).toHaveBeenCalledTimes(10);
		expect(tracker.getState().activeCount).toBe(0);
		// Zero Discover reloads while user stays on SourcesView!
		expect(discoverRefreshes).toEqual([]);
		expect(coordinator.hasPendingDiscoverRefresh()).toBe(true);

		const upsertedSources = appliedDeltas
			.filter((delta) => 'sourceUpsert' in delta)
			.map((delta) => delta.sourceUpsert as { id: number; last_status: string | null });
		expect(upsertedSources).toEqual([
			expect.objectContaining({
				id: 21,
				name: 'Large Sci-Fi Feed',
				label: 'Large Sci-Fi Feed',
				is_custom: true,
				last_status: 'ok:60'
			}),
			expect.objectContaining({
				id: 22,
				name: 'Unverified Blog',
				label: 'Unverified Blog',
				is_custom: true,
				last_status: 'unverified:0'
			}),
			expect.objectContaining({
				id: 21,
				name: 'Large Sci-Fi Feed',
				label: 'Large Sci-Fi Feed',
				is_custom: true,
				last_status: 'filtered:0'
			})
		]);
		// Source #23 had a newer sequence number and was NOT overwritten by the older background chain.
		expect(upsertedSources.some((s) => s.id === 23)).toBe(false);

		tracker.destroy();
	});

	it('tracks delayed csv-import and goodreads-csv jobs as active scoring and announces completion instead of clearing silently', async () => {
		const CSV_SCORE_UUID = 'dd0e8400-e29b-41d4-a716-446655440008';
		const GOODREADS_SCORE_UUID = 'ee0e8400-e29b-41d4-a716-446655440009';
		const completionNotices: string[] = [];
		const failureNotices: string[] = [];
		let pendingClearedCount = 0;

		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				Response.json({
					id: CSV_SCORE_UUID,
					kind: 'score',
					status: 'running',
					progress: 0.4,
					result: null,
					error: null
				})
			)
			.mockResolvedValueOnce(
				Response.json({
					id: GOODREADS_SCORE_UUID,
					kind: 'score',
					status: 'failed',
					progress: 0.2,
					result: null,
					error: null
				})
			)
			.mockResolvedValueOnce(
				Response.json({
					id: CSV_SCORE_UUID,
					kind: 'score',
					status: 'complete',
					progress: 1,
					result: { scored: 18 },
					error: null
				})
			);

		const tracker = createJobTracker({
			fetchImpl: fetchMock as unknown as typeof fetch,
			onCompletionNotice: (msg) => completionNotices.push(msg),
			onFailureNotice: (msg) => failureNotices.push(msg),
			onPendingCleared: () => {
				pendingClearedCount += 1;
			}
		});

		// Even if a score job was tracked earlier under a non-generic history key, a delayed CSV import
		// deduplicating onto the same job_id upgrades actionKey and enables completion announcement.
		tracker.track({
			jobIds: [CSV_SCORE_UUID],
			actionKey: 'history-rating'
		});
		tracker.track({
			jobIds: [CSV_SCORE_UUID],
			actionKey: 'csv-import',
			announceCompletion: true
		});
		tracker.track({
			jobIds: [GOODREADS_SCORE_UUID],
			actionKey: 'goodreads-csv',
			announceCompletion: true
		});

		expect(tracker.getState().scoringActive).toBe(true);
		expect(tracker.getState().pendingNoticeCount).toBe(2);
		expect(tracker.getState().pendingActionKeys.has('csv-import')).toBe(true);
		expect(tracker.getState().pendingActionKeys.has('goodreads-csv')).toBe(true);

		// Poll 1: CSV_SCORE_UUID still running, GOODREADS_SCORE_UUID fails with fallback notice.
		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(tracker.getState().scoringActive).toBe(true);
		expect(tracker.getState().pendingNoticeCount).toBe(1);
		expect(failureNotices).toEqual(['Recommendation refresh failed.']);
		expect(pendingClearedCount).toBe(0);

		// Poll 2: CSV_SCORE_UUID settles and announces completion notice rather than firing onPendingCleared silently.
		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(tracker.getState().scoringActive).toBe(false);
		expect(tracker.getState().pendingNoticeCount).toBe(0);
		expect(completionNotices).toEqual(['Recommendations refreshed.']);
		expect(pendingClearedCount).toBe(0);

		expect(
			formatCompletedJobNotice({
				id: GOODREADS_SCORE_UUID,
				kind: 'score',
				actionKey: 'goodreads-csv',
				sourceId: null,
				announceCompletion: true,
				result: { scored: 10 },
				error: null
			})
		).toBe('Recommendations refreshed.');

		tracker.destroy();
	});

	it('extracts paste-source job_id, tracks it as active scoring, fences stale score completions, and refreshes Discover on settlement', async () => {
		const STALE_SCORE_UUID = 'ff0e8400-e29b-41d4-a716-446655440010';
		const PASTE_SCORE_UUID = 'ff0e8400-e29b-41d4-a716-446655440011';
		const discoverRefreshes: Array<{ resetPagination: boolean; refreshDecisions: boolean }> = [];

		expect(
			extractQueuedJobIds({
				message: 'Imported 3 books from NYT Notable Books 2026.',
				job_id: PASTE_SCORE_UUID,
				pastedSourceImport: { id: 42, name: 'NYT Notable Books 2026', imported: 3 }
			})
		).toEqual([PASTE_SCORE_UUID]);

		const fetchMock = vi
			.fn()
			.mockResolvedValueOnce(
				Response.json({
					id: STALE_SCORE_UUID,
					kind: 'score',
					status: 'complete',
					progress: 1,
					result: { scored: 5 },
					error: null
				})
			)
			.mockResolvedValueOnce(
				Response.json({
					id: PASTE_SCORE_UUID,
					kind: 'score',
					status: 'running',
					progress: 0.5,
					result: null,
					error: null
				})
			)
			.mockResolvedValueOnce(
				Response.json({
					id: PASTE_SCORE_UUID,
					kind: 'score',
					status: 'complete',
					progress: 1,
					result: { scored: 12 },
					error: null
				})
			);

		let coordinator!: ReturnType<typeof createActionJobCoordinator>;
		const tracker = createJobTracker({
			fetchImpl: fetchMock as unknown as typeof fetch,
			onSettled: async (batch) => {
				await coordinator.handleSettledBatch(batch);
			}
		});
		coordinator = createActionJobCoordinator({
			getActiveView: () => 'discover',
			getTrackerState: () => tracker.getState(),
			applyDelta: () => {},
			refreshDiscoverWorkspace: async (options) => {
				discoverRefreshes.push(options);
			}
		});

		// Track an earlier score job, then record a newer paste-source mutation.
		const earlierSeq = coordinator.recordAction('history-rating');
		tracker.track({
			jobIds: [STALE_SCORE_UUID],
			actionKey: 'history-rating',
			trackedSeq: earlierSeq
		});

		const pasteSeq = coordinator.recordAction('paste-source');
		tracker.track({
			jobIds: [PASTE_SCORE_UUID],
			actionKey: 'paste-source',
			trackedSeq: pasteSeq
		});

		expect(tracker.getState().activeCount).toBe(2);
		expect(tracker.getState().scoringActive).toBe(true);

		// Poll 1: earlier score settles but is fenced by paste-source advancing latestScoreMutationSeq;
		// PASTE_SCORE_UUID is still running so Discover should not refresh yet.
		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(tracker.getState().activeCount).toBe(1);
		expect(tracker.getState().scoringActive).toBe(true);
		expect(discoverRefreshes).toHaveLength(0);

		// Poll 2: PASTE_SCORE_UUID settles and triggers Discover refresh.
		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(tracker.getState().activeCount).toBe(0);
		expect(tracker.getState().scoringActive).toBe(false);
		expect(discoverRefreshes).toHaveLength(1);

		tracker.destroy();
	});

	it('applies settled sources in place when an association:* job completes', async () => {
		const ASSOC_UUID = '990e8400-e29b-41d4-a716-446655440009';
		const deltas: Array<Record<string, unknown>> = [];
		const discoverRefreshes: Array<{ resetPagination?: boolean } | undefined> = [];

		const fetchMock = vi.fn().mockResolvedValueOnce(
			Response.json({
				id: ASSOC_UUID,
				kind: 'association:openlibrary',
				status: 'complete',
				progress: 1,
				result: {
					provider: 'openlibrary_lists',
					persisted: 3,
					sources: [
						{
							id: 77,
							name: 'Association · openlibrary_lists',
							url: 'association://openlibrary_lists',
							kind: 'association',
							enabled: 1,
							lifecycle: 'permanent',
							last_status: 'ok:3',
							last_scanned_at: '2026-12-10T12:00:00Z',
							last_attempted_at: '2026-12-10T12:00:00Z'
						}
					]
				},
				error: null
			})
		);

		let coordinator!: ReturnType<typeof createActionJobCoordinator>;
		const tracker = createJobTracker({
			fetchImpl: fetchMock as unknown as typeof fetch,
			onSettled: async (batch) => {
				await coordinator.handleSettledBatch(batch);
			}
		});
		coordinator = createActionJobCoordinator({
			getActiveView: () => 'discover',
			getTrackerState: () => tracker.getState(),
			applyDelta: (delta) => {
				deltas.push(delta as Record<string, unknown>);
			},
			refreshDiscoverWorkspace: async (options) => {
				discoverRefreshes.push(options);
			}
		});

		const seq = coordinator.recordAction('association-run');
		tracker.track({
			jobIds: [ASSOC_UUID],
			actionKey: 'association-run',
			trackedSeq: seq
		});

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);

		const upserts = deltas.filter((d) => 'sourceUpsert' in d).map((d) => d.sourceUpsert);
		expect(upserts).toEqual([
			expect.objectContaining({
				id: 77,
				kind: 'association',
				last_status: 'ok:3',
				last_scanned_at: '2026-12-10T12:00:00Z'
			})
		]);
		expect(discoverRefreshes).toHaveLength(1);

		tracker.destroy();
	});
});
