import { afterEach, describe, expect, it, vi } from 'vitest';

const { engineMock, EngineHttpError } = vi.hoisted(() => {
	class MockEngineHttpError extends Error {
		status: number;
		constructor(status: number, message: string) {
			super(message);
			this.status = status;
		}
	}
	return {
		engineMock: vi.fn(),
		EngineHttpError: MockEngineHttpError
	};
});

vi.mock('#lib/server/engine.js', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/server/engine.js')>()),
	engine: engineMock,
	engineStatus: (err: unknown) =>
		err && typeof err === 'object' && 'status' in err && typeof err.status === 'number'
			? err.status
			: 502,
	message: (err: unknown) => (err instanceof Error ? err.message : 'Engine unavailable')
}));

import { GET } from './quality/+server';

afterEach(() => vi.clearAllMocks());

describe('GET /api/candidates/quality', () => {
	it('returns normalized catalog quality summary with private no-store caching and zero overview calls', async () => {
		engineMock.mockResolvedValue({
			statuses: [
				{ quality_status: 'accepted', count: 120 },
				{ quality_status: 'quarantine', count: 8 }
			],
			identifiers: { total: 128, with_isbn13: 105, with_catalog_match: 118 },
			flags: { catalog_unmatched: 10 },
			version: 'candidate-quality-v4',
			audit: {
				status: 'running',
				active: true,
				mode: 'full',
				last_mode: 'full',
				batch_size: 50,
				subbatch_size: 10,
				remaining: 35,
				progress: 0.72,
				started_at: '2026-11-28T10:00:00Z',
				completed_at: null,
				job_id: 'job-audit-99',
				last_error: null,
				can_retry: false
			}
		});

		const response = await GET({} as never);
		expect(response.status).toBe(200);
		expect(response.headers.get('cache-control')).toBe('private, no-store');
		expect(engineMock).toHaveBeenCalledTimes(1);
		expect(engineMock).toHaveBeenCalledWith('/api/candidates/quality');
		expect(await response.json()).toEqual({
			statuses: [
				{ quality_status: 'accepted', count: 120 },
				{ quality_status: 'quarantine', count: 8 }
			],
			identifiers: { total: 128, with_isbn13: 105, with_catalog_match: 118 },
			flags: { catalog_unmatched: 10 },
			version: 'candidate-quality-v4',
			audit: {
				status: 'running',
				active: true,
				mode: 'full',
				last_mode: 'full',
				batch_size: 50,
				subbatch_size: 10,
				remaining: 35,
				progress: 0.72,
				started_at: '2026-11-28T10:00:00Z',
				completed_at: null,
				job_id: 'job-audit-99',
				last_error: null,
				can_retry: false
			}
		});
	});

	it('forwards engine error status with a clean JSON message', async () => {
		engineMock.mockRejectedValue(new EngineHttpError(503, 'Engine temporarily unavailable.'));

		const response = await GET({} as never);
		expect(response.status).toBe(503);
		expect(await response.json()).toEqual({
			message: 'Engine temporarily unavailable.'
		});
	});
});
