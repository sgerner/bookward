import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
	JOB_MAX_CONSECUTIVE_POLL_ERRORS,
	JOB_POLL_INTERVAL_MS,
	createJobTracker,
	extractQueuedJobIds,
	formatCompletedJobNotice,
	formatFailedJobNotice,
	isUuidJobId,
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
});
