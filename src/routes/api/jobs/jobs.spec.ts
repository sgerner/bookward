import { afterEach, describe, expect, it, vi } from 'vitest';
import { SESSION_COOKIE } from '#lib/server/cookies.js';
import {
	EngineError,
	SERVICE_AUTH_MISMATCH_CODE,
	SERVICE_AUTH_MISMATCH_MESSAGE
} from '#lib/server/engine.js';

const { engineMock } = vi.hoisted(() => ({ engineMock: vi.fn() }));

vi.mock('#lib/server/engine.js', async (importOriginal) => ({
	...(await importOriginal<typeof import('#lib/server/engine.js')>()),
	engine: engineMock
}));

import { handle } from '../../../hooks.server';
import { GET } from './[id]/+server';

afterEach(() => vi.clearAllMocks());

const VALID_UUID = '550e8400-e29b-41d4-a716-446655440000';

function makeCookies(token?: string) {
	return {
		get: (name: string) => (name === SESSION_COOKIE ? token : undefined)
	};
}

describe('GET /api/jobs/[id]', () => {
	it('returns 401 when no session cookie or authenticated user is present', async () => {
		const response = await GET({
			params: { id: VALID_UUID },
			cookies: makeCookies(undefined),
			request: new Request(`http://bookward.test/api/jobs/${VALID_UUID}`),
			locals: { user: null }
		} as never);

		expect(response.status).toBe(401);
		expect(response.headers.get('cache-control')).toBe('private, no-store');
		expect(await response.json()).toEqual({
			detail: 'Authentication required. Sign in again to continue.',
			message: 'Authentication required. Sign in again to continue.'
		});
		expect(engineMock).not.toHaveBeenCalled();
	});

	it('returns 400 when the job ID is not a valid UUID', async () => {
		for (const badId of ['not-a-uuid', '12345', '../sources', 'job-1234567890', '']) {
			const response = await GET({
				params: { id: badId },
				cookies: makeCookies('session-secret'),
				request: new Request(`http://bookward.test/api/jobs/${encodeURIComponent(badId)}`),
				locals: { user: { user_id: 'u1' } }
			} as never);

			expect(response.status).toBe(400);
			expect(await response.json()).toEqual({
				detail: 'Invalid job ID.',
				message: 'Invalid job ID.'
			});
		}
		expect(engineMock).not.toHaveBeenCalled();
	});

	it('proxies valid UUID requests, strips worker lease_token and heartbeat_at, and normalizes progress', async () => {
		const followupUuid = '660e8400-e29b-41d4-a716-446655440001';
		engineMock.mockResolvedValueOnce({
			id: VALID_UUID,
			kind: 'source:14',
			status: 'complete',
			progress: 0.4,
			result: JSON.stringify({
				imported: 5,
				score_job_id: followupUuid,
				lease_token: 'worker-secret-lease',
				nested: { lease_token: 'nested-lease', kept: true }
			}),
			error: null,
			created_at: '2026-11-28T10:00:00Z',
			started_at: '2026-11-28T10:00:01Z',
			finished_at: '2026-11-28T10:00:03Z',
			heartbeat_at: '2026-11-28T10:00:02Z',
			lease_token: 'worker-lease-token-999'
		});

		const response = await GET({
			params: { id: VALID_UUID },
			cookies: makeCookies(undefined),
			request: new Request(`http://bookward.test/api/jobs/${VALID_UUID}`, {
				headers: { cookie: `${SESSION_COOKIE}=cookie-from-header` }
			}),
			locals: {}
		} as never);

		expect(response.status).toBe(200);
		expect(response.headers.get('cache-control')).toBe('private, no-store');
		expect(engineMock).toHaveBeenCalledWith(`/api/jobs/${VALID_UUID}`);

		const body = await response.json();
		expect(body).toEqual({
			id: VALID_UUID,
			kind: 'source:14',
			status: 'complete',
			progress: 1,
			result: {
				imported: 5,
				score_job_id: followupUuid,
				nested: { kept: true }
			},
			error: null,
			created_at: '2026-11-28T10:00:00Z',
			started_at: '2026-11-28T10:00:01Z',
			finished_at: '2026-11-28T10:00:03Z'
		});
		expect('lease_token' in body).toBe(false);
		expect('heartbeat_at' in body).toBe(false);
	});

	it('sanitizes engine tracebacks, filesystem paths, SQLite internals, and URL credentials in error and result fields', async () => {
		engineMock.mockResolvedValueOnce({
			id: VALID_UUID,
			kind: 'sync',
			status: 'failed',
			progress: 0.5,
			result: JSON.stringify({
				status: 'failed',
				error: 'sqlite3.OperationalError: database is locked at /var/lib/bookward/afterword.db',
				channels: [
					{
						channel: 'discord',
						status: 'failed',
						error: 'Client error for https://user:supersecret@discord.example.test/webhook'
					}
				]
			}),
			error: 'Traceback (most recent call last):\n  File "/app/engine/main.py", line 99',
			lease_token: 'secret-lease'
		});

		const response = await GET({
			params: { id: VALID_UUID },
			cookies: makeCookies('session-1'),
			request: new Request(`http://bookward.test/api/jobs/${VALID_UUID}`),
			locals: { user: { user_id: 'u1' } }
		} as never);

		expect(response.status).toBe(200);
		const body = await response.json();
		expect(body.status).toBe('failed');
		expect(body.progress).toBe(0.5);
		expect(body.error).toBe('The request could not be completed.');
		expect(JSON.stringify(body)).not.toContain('Traceback');
		expect(JSON.stringify(body)).not.toContain('/var/lib/bookward');
		expect(JSON.stringify(body)).not.toContain('sqlite3');
		expect(JSON.stringify(body)).not.toContain('supersecret');
		expect(JSON.stringify(body)).not.toContain('secret-lease');
	});

	it('forwards upstream EngineError status codes cleanly and preserves service_auth_mismatch codes', async () => {
		engineMock
			.mockRejectedValueOnce(new EngineError('Job not found', 404))
			.mockRejectedValueOnce(
				new EngineError(
					SERVICE_AUTH_MISMATCH_MESSAGE,
					503,
					undefined,
					true,
					SERVICE_AUTH_MISMATCH_CODE
				)
			);

		const response = await GET({
			params: { id: VALID_UUID },
			cookies: makeCookies('session-1'),
			request: new Request(`http://bookward.test/api/jobs/${VALID_UUID}`),
			locals: { user: { user_id: 'u1' } }
		} as never);

		expect(response.status).toBe(404);
		expect(await response.json()).toEqual({
			detail: 'Job not found',
			message: 'Job not found'
		});

		const mismatchResponse = await GET({
			params: { id: VALID_UUID },
			cookies: makeCookies('session-1'),
			request: new Request(`http://bookward.test/api/jobs/${VALID_UUID}`),
			locals: { user: { user_id: 'u1' } }
		} as never);

		expect(mismatchResponse.status).toBe(503);
		expect(await mismatchResponse.json()).toEqual({
			detail: SERVICE_AUTH_MISMATCH_MESSAGE,
			message: SERVICE_AUTH_MISMATCH_MESSAGE,
			code: SERVICE_AUTH_MISMATCH_CODE
		});
	});

	it('normalizes completed/cancelled/finished_at terminal status variants and sanitizes nested source error statuses', async () => {
		engineMock
			.mockResolvedValueOnce({
				id: VALID_UUID,
				kind: 'source:7',
				status: 'cancelled',
				progress: 0.2,
				result: JSON.stringify({
					source_id: 7,
					source: {
						id: 7,
						name: 'Private Feed',
						url: 'https://books.example/feed.xml',
						last_status:
							'error:Client error for https://reader:topsecret@books.example/feed.xml at /var/lib/bookward/db.sqlite'
					}
				}),
				error: null
			})
			.mockResolvedValueOnce({
				id: VALID_UUID,
				kind: 'score',
				status: 'DONE',
				progress: 0.7,
				result: JSON.stringify({ scored: 9 }),
				error: null,
				finished_at: '2026-12-02T12:00:00Z'
			});

		const cancelledRes = await GET({
			params: { id: VALID_UUID },
			cookies: makeCookies('session-1'),
			request: new Request(`http://bookward.test/api/jobs/${VALID_UUID}`),
			locals: { user: { user_id: 'u1' } }
		} as never);
		const cancelledBody = await cancelledRes.json();
		expect(cancelledBody.status).toBe('failed');
		expect(JSON.stringify(cancelledBody)).not.toContain('topsecret');
		expect(JSON.stringify(cancelledBody)).not.toContain('/var/lib/bookward');
		expect(cancelledBody.result.source.last_status).toMatch(/^error:/);

		const doneRes = await GET({
			params: { id: VALID_UUID },
			cookies: makeCookies('session-1'),
			request: new Request(`http://bookward.test/api/jobs/${VALID_UUID}`),
			locals: { user: { user_id: 'u1' } }
		} as never);
		const doneBody = await doneRes.json();
		expect(doneBody.status).toBe('complete');
		expect(doneBody.progress).toBe(1);
	});

	it('enforces x-bookward-profile mismatch 409 protection via hooks.server.ts', async () => {
		engineMock.mockImplementation(async (path: string) => {
			if (path === '/auth/me') {
				return {
					id: 1,
					username: 'reader',
					display_name: 'Reader',
					role: 'admin',
					profile_id: 'profile-b',
					must_change_password: false,
					auth_methods: ['password']
				};
			}
			throw new Error(`Unexpected engine call: ${path}`);
		});

		const url = new URL(`http://bookward.test/api/jobs/${VALID_UUID}`);
		const response = await handle({
			event: {
				url,
				request: new Request(url, {
					method: 'GET',
					headers: { 'x-bookward-profile': 'profile-a' }
				}),
				cookies: {
					get: (name: string) => (name === SESSION_COOKIE ? 'valid-session' : undefined),
					delete: vi.fn()
				},
				locals: {},
				getClientAddress: () => '127.0.0.1'
			} as never,
			resolve: vi.fn()
		});

		expect(response.status).toBe(409);
		expect(engineMock).toHaveBeenCalledTimes(1);
		expect(engineMock).toHaveBeenCalledWith('/auth/me', {
			headers: { 'x-bookward-session': 'valid-session' }
		});
	});
});
