import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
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
	type ActionJobView,
	type JobTrackerSnapshot,
	type SettledJobRecord
} from './job-tracker';

const SYNC_UUID = '550e8400-e29b-41d4-a716-446655440000';
const REBUILD_UUID = '660e8400-e29b-41d4-a716-446655440001';
const SOURCE_UUID = '770e8400-e29b-41d4-a716-446655440002';
const SCORE_UUID = '880e8400-e29b-41d4-a716-446655440003';
const SCORE_2_UUID = '990e8400-e29b-41d4-a716-446655440004';
const SCORE_3_UUID = 'aa0e8400-e29b-41d4-a716-446655440005';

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
		expect(tracker.getState().scanningSourceIds.has(14)).toBe(false);
		expect(tracker.getState().activeCount).toBe(1);
		expect(settledBatches).toHaveLength(1);
		expect(settledBatches[0].completed[0].id).toBe(SOURCE_UUID);

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(fetchMock).toHaveBeenCalledTimes(3);
		expect(tracker.getState().activeCount).toBe(0);
		expect(settledBatches).toHaveLength(2);
		expect(settledBatches[1].completed[0].id).toBe(SCORE_UUID);
		expect(completionNotices).toEqual([]);

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS * 10);
		expect(fetchMock).toHaveBeenCalledTimes(3);
		expect(states.at(-1)?.activeCount).toBe(0);

		tracker.destroy();
	});

	it('stops polling after bounded consecutive 5xx poll errors and recovers cleanly on subsequent retry', async () => {
		const failureNotices: string[] = [];
		const discoverRefreshes: Array<{ resetPagination: boolean; refreshDecisions: boolean }> = [];
		let pollOutcome: 'fail503' | 'complete' = 'fail503';

		const fetchMock = vi.fn().mockImplementation(async (url: string) => {
			if (pollOutcome === 'fail503') {
				return Response.json(
					{ detail: "Bookward's recommendation engine is unavailable." },
					{ status: 503 }
				);
			}
			const id = url.split('/').pop() ?? SCORE_2_UUID;
			return Response.json({
				id,
				kind: 'score',
				status: 'complete',
				progress: 1,
				result: { scored: 12 },
				error: null
			});
		});

		const coordinator = createActionJobCoordinator({
			getActiveView: () => 'discover',
			getTrackerState: () => tracker.getState(),
			applyDelta: () => {},
			refreshDiscoverWorkspace: async (opts) => {
				discoverRefreshes.push(opts);
			}
		});

		const tracker = createJobTracker({
			fetchImpl: fetchMock as unknown as typeof fetch,
			onSettled: (batch) => coordinator.handleSettledBatch(batch),
			onFailureNotice: (msg, job) => {
				if (!coordinator.isSupersededScoreFailure(job)) {
					failureNotices.push(msg);
				}
			}
		});

		const fence1 = coordinator.beginScoreMutation('history-rating');
		tracker.track({
			jobIds: [SCORE_UUID],
			actionKey: 'history-rating',
			trackedSeq: fence1.seq
		});
		fence1.finish();

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS * JOB_MAX_CONSECUTIVE_POLL_ERRORS);
		expect(fetchMock).toHaveBeenCalledTimes(JOB_MAX_CONSECUTIVE_POLL_ERRORS);
		expect(tracker.getState().activeCount).toBe(0);
		expect(tracker.getState().scoringActive).toBe(false);
		// Failed score job must NOT reload Discover with unverified state, and polling must stop at 0 extra calls.
		expect(discoverRefreshes).toEqual([]);
		expect(failureNotices).toEqual(["Bookward's recommendation engine is unavailable."]);

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS * 5);
		expect(fetchMock).toHaveBeenCalledTimes(JOB_MAX_CONSECUTIVE_POLL_ERRORS);

		// Subsequent user rating edit recovers cleanly and refreshes Discover once from rank 1.
		pollOutcome = 'complete';
		const fence2 = coordinator.beginScoreMutation('history-rating');
		tracker.track({
			jobIds: [SCORE_2_UUID],
			actionKey: 'history-rating',
			trackedSeq: fence2.seq
		});
		fence2.finish();

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(fetchMock).toHaveBeenCalledTimes(JOB_MAX_CONSECUTIVE_POLL_ERRORS + 1);
		expect(discoverRefreshes).toEqual([{ resetPagination: true, refreshDecisions: false }]);

		tracker.destroy();
	});

	it('fences out-of-order score completions, failed follow-up mutations, and superseded score job failures', async () => {
		const discoverRefreshes: Array<{ resetPagination: boolean; refreshDecisions: boolean }> = [];
		const failureNotices: string[] = [];
		let historyScoreInvalidations = 0;

		const pollResponses = new Map<string, () => Response>();
		const fetchMock = vi.fn().mockImplementation(async (url: string) => {
			const id = decodeURIComponent(url.slice('/api/jobs/'.length));
			const responder = pollResponses.get(id);
			return responder
				? responder()
				: Response.json({ id, kind: 'score', status: 'running', progress: 0.2, error: null });
		});

		const coordinator = createActionJobCoordinator({
			getActiveView: () => 'discover',
			getTrackerState: () => tracker.getState(),
			pollActiveJobs: () => tracker.pollNow(),
			applyDelta: () => {},
			refreshDiscoverWorkspace: async (opts) => {
				discoverRefreshes.push(opts);
			},
			invalidateReadingHistoryScores: () => {
				historyScoreInvalidations += 1;
			}
		});

		const tracker = createJobTracker({
			fetchImpl: fetchMock as unknown as typeof fetch,
			onSettled: (batch) => coordinator.handleSettledBatch(batch),
			onFailureNotice: (msg, job) => {
				if (!coordinator.isSupersededScoreFailure(job)) {
					failureNotices.push(msg);
				}
			}
		});

		// Scenario A: Newer score job (seq 2) settles FIRST while older score job (seq 1) is still running,
		// and then older score job (seq 1) fails or completes out of order.
		const fence1 = coordinator.beginScoreMutation('history-rating');
		tracker.track({ jobIds: [SCORE_UUID], actionKey: 'history-rating', trackedSeq: fence1.seq });
		fence1.finish();

		const fence2 = coordinator.beginScoreMutation('history-date');
		tracker.track({ jobIds: [SCORE_2_UUID], actionKey: 'history-date', trackedSeq: fence2.seq });
		fence2.finish();

		// Poll 1: SCORE_2_UUID (newer) finishes first; SCORE_UUID (older) is still running.
		pollResponses.set(SCORE_2_UUID, () =>
			Response.json({ id: SCORE_2_UUID, kind: 'score', status: 'complete', result: { scored: 10 } })
		);
		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		// Must hold refresh while SCORE_UUID is still running so Discover does not double-reload!
		expect(discoverRefreshes).toEqual([]);
		expect(coordinator.hasPendingDiscoverRefresh()).toBe(true);

		// Poll 2: Superseded SCORE_UUID fails -> suppressed stale failure toast, AND pending refresh from SCORE_2_UUID flushes once!
		pollResponses.set(SCORE_UUID, () =>
			Response.json({
				id: SCORE_UUID,
				kind: 'score',
				status: 'failed',
				error: 'Superseded worker cancelled'
			})
		);
		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(failureNotices).toEqual([]);
		expect(discoverRefreshes).toEqual([{ resetPagination: true, refreshDecisions: false }]);
		expect(coordinator.hasPendingDiscoverRefresh()).toBe(false);

		// Scenario B: Late out-of-order completion with seq < latestFlushedScoreSeq arrives AFTER SCORE_2_UUID already flushed:
		await coordinator.handleSettledBatch({
			completed: [
				{
					id: SOURCE_UUID,
					kind: 'score',
					actionKey: 'history-rating',
					sourceId: null,
					announceCompletion: false,
					trackedSeq: fence1.seq,
					result: { scored: 10 },
					error: null
				}
			],
			failed: [],
			dropped: []
		});
		// Zero redundant Discover refresh or History score invalidation!
		expect(discoverRefreshes).toHaveLength(1);
		expect(historyScoreInvalidations).toBe(1);

		// Scenario C: Earlier score job completes while a second PUT mutation is in-flight, and the second PUT fails HTTP 500!
		const fence3 = coordinator.beginScoreMutation('history-rating');
		tracker.track({ jobIds: [SCORE_3_UUID], actionKey: 'history-rating', trackedSeq: fence3.seq });
		fence3.finish();

		const failedSecondPutFence = coordinator.beginScoreMutation('history-rating');
		pollResponses.set(SCORE_3_UUID, () =>
			Response.json({ id: SCORE_3_UUID, kind: 'score', status: 'complete', result: { scored: 15 } })
		);
		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		// Deferred while failedSecondPutFence is still in-flight:
		expect(discoverRefreshes).toHaveLength(1);
		expect(coordinator.hasPendingDiscoverRefresh()).toBe(true);

		// Second PUT fails before queueing any job -> finish() flushes SCORE_3_UUID's pending Discover refresh!
		failedSecondPutFence.finish();
		await Promise.resolve();
		await Promise.resolve();
		expect(discoverRefreshes).toHaveLength(2);
		expect(discoverRefreshes[1]).toEqual({ resetPagination: true, refreshDecisions: false });
		expect(coordinator.hasPendingDiscoverRefresh()).toBe(false);

		tracker.destroy();
	});

	it('defers Discover refresh across non-Discover views, flushes on view return or pagination, and aborts cleanly on profile/restore reset', async () => {
		let activeView: ActionJobView = 'decisions';
		let profileHeader = 'profile-a';
		const seenHeaders: string[] = [];
		const discoverRefreshes: Array<{ resetPagination: boolean; refreshDecisions: boolean }> = [];

		let resolveInFlightPoll: ((res: Response) => void) | null = null;
		const fetchMock = vi
			.fn()
			.mockImplementationOnce(async (_url: string, init?: RequestInit) => {
				const h = new Headers(init?.headers);
				seenHeaders.push(h.get('x-bookward-profile') ?? '');
				return Response.json({
					id: SCORE_UUID,
					kind: 'score',
					status: 'complete',
					result: { scored: 9 },
					error: null
				});
			})
			.mockImplementationOnce(
				(_url: string, init?: RequestInit) =>
					new Promise<Response>((resolve) => {
						const h = new Headers(init?.headers);
						seenHeaders.push(h.get('x-bookward-profile') ?? '');
						resolveInFlightPoll = resolve;
					})
			)
			.mockImplementationOnce(async (_url: string, init?: RequestInit) => {
				const h = new Headers(init?.headers);
				seenHeaders.push(h.get('x-bookward-profile') ?? '');
				return Response.json({
					id: SCORE_3_UUID,
					kind: 'score',
					status: 'complete',
					result: { scored: 7 },
					error: null
				});
			});

		const coordinator = createActionJobCoordinator({
			getActiveView: () => activeView,
			getTrackerState: () => tracker.getState(),
			pollActiveJobs: () => tracker.pollNow(),
			applyDelta: () => {},
			refreshDiscoverWorkspace: async (opts) => {
				discoverRefreshes.push(opts);
			}
		});

		const tracker = createJobTracker({
			fetchImpl: fetchMock as unknown as typeof fetch,
			getHeaders: () => ({ 'x-bookward-profile': profileHeader }),
			onSettled: (batch) => coordinator.handleSettledBatch(batch)
		});

		// 1. Score job settles while viewing Reading History ('decisions') -> deferred across 'saved' & 'settings' until 'discover'.
		const fence1 = coordinator.beginScoreMutation('history-rating');
		tracker.track({ jobIds: [SCORE_UUID], actionKey: 'history-rating', trackedSeq: fence1.seq });
		fence1.finish();

		await vi.advanceTimersByTimeAsync(JOB_POLL_INTERVAL_MS);
		expect(discoverRefreshes).toEqual([]);
		expect(coordinator.hasPendingDiscoverRefresh()).toBe(true);

		activeView = 'saved';
		expect(await coordinator.flushDiscoverRefresh()).toBe(false);
		activeView = 'settings';
		expect(await coordinator.flushDiscoverRefresh()).toBe(false);
		expect(discoverRefreshes).toEqual([]);

		activeView = 'discover';
		expect(await coordinator.flushDiscoverRefresh()).toBe(true);
		expect(discoverRefreshes).toEqual([{ resetPagination: true, refreshDecisions: false }]);

		// 2. Profile switch resets both tracker and coordinator, aborting in-flight poll and invalidating pre-switch mutation handles.
		const preSwitchFence = coordinator.beginScoreMutation('history-rating');
		tracker.track({ jobIds: [SCORE_2_UUID], actionKey: 'history-rating', trackedSeq: preSwitchFence.seq });
		const slowPoll = tracker.pollNow();

		profileHeader = 'profile-b';
		tracker.reset();
		coordinator.reset();
		preSwitchFence.finish();

		resolveInFlightPoll!(
			Response.json({ id: SCORE_2_UUID, kind: 'score', status: 'complete', result: { scored: 99 } })
		);
		await slowPoll;
		// Pre-switch job must NOT refresh profile-b's Discover!
		expect(discoverRefreshes).toHaveLength(1);
		expect(coordinator.hasPendingDiscoverRefresh()).toBe(false);

		// 3. On Discover, paginating ('Load more') right after an edit polls active score job immediately and flushes from rank 1!
		const fence3 = coordinator.beginScoreMutation('shortlist-read-42');
		tracker.track({
			jobIds: [SCORE_3_UUID],
			actionKey: 'shortlist-read-42',
			trackedSeq: fence3.seq
		});
		fence3.finish();

		// Before the 1500ms interval fires, user triggers pagination -> flushBeforeDiscoverPagination polls SCORE_3_UUID and flushes!
		expect(await coordinator.flushBeforeDiscoverPagination()).toBe(true);
		expect(discoverRefreshes).toHaveLength(2);
		expect(discoverRefreshes[1]).toEqual({ resetPagination: true, refreshDecisions: false });
		expect(seenHeaders).toEqual(['profile-a', 'profile-a', 'profile-b']);

		tracker.destroy();
	});

	it('reuses #441 deltas without Discover reloads, formats notices, and normalizes overviewJobs', async () => {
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

		const appliedDeltas: unknown[] = [];
		const discoverRefreshes: unknown[] = [];
		let historyReloads = 0;

		const coordinator = createActionJobCoordinator({
			getActiveView: () => 'discover',
			getTrackerState: () => createEmptyJobTrackerSnapshot(),
			applyDelta: (delta) => appliedDeltas.push(delta),
			refreshDiscoverWorkspace: async (opts) => {
				discoverRefreshes.push(opts);
			},
			reloadReadingHistoryItems: () => {
				historyReloads += 1;
			}
		});

		const seq = coordinator.recordAction('digest-run');
		await coordinator.handleSettledBatch({
			completed: [
				{
					id: SYNC_UUID,
					kind: 'digest:manual',
					actionKey: 'digest-run',
					sourceId: null,
					announceCompletion: true,
					trackedSeq: seq,
					result: { status: 'sent', items: 2, digest: { enabled: true } },
					error: null
				},
				{
					id: SOURCE_UUID,
					kind: 'read_work_identities',
					actionKey: 'shortlist-read-7',
					sourceId: null,
					announceCompletion: false,
					trackedSeq: seq,
					result: { updated: 1, remaining: 0 },
					error: null
				}
			],
			failed: [],
			dropped: []
		});

		expect(discoverRefreshes).toEqual([]);
		expect(historyReloads).toBe(1);
		expect(appliedDeltas).toEqual([{ profile: { digest: { enabled: true } } }]);
	});
});
