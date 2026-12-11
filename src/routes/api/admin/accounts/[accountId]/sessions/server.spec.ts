import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { engine } = vi.hoisted(() => ({
	engine: vi.fn()
}));

vi.mock('#lib/server/engine.js', async (importOriginal) => {
	const actual = await importOriginal<typeof import('#lib/server/engine.js')>();
	return {
		...actual,
		engine
	};
});

import { EngineError } from '#lib/server/engine.js';
import { GET } from './+server';

describe('GET /api/admin/accounts/[accountId]/sessions', () => {
	beforeEach(() => engine.mockReset());
	afterEach(() => engine.mockReset());

	it('returns active sessions with private no-store cache headers', async () => {
		engine.mockResolvedValueOnce({
			account_id: 'acct-maya',
			sessions: [
				{
					session_id: 'sess-1',
					client_label: 'Safari on iPhone',
					auth_method: 'password',
					ip_prefix: '192.168.1.0/24',
					created_at: '2026-12-08T19:10:00+00:00',
					last_seen_at: '2026-12-09T08:30:00+00:00',
					idle_expires_at: '2026-12-16T08:30:00+00:00',
					absolute_expires_at: '2027-01-07T19:10:00+00:00'
				}
			]
		});

		const response = await GET({ params: { accountId: 'acct-maya' } } as never);
		expect(response.status).toBe(200);
		expect(response.headers.get('cache-control')).toBe('private, no-store');
		expect(engine).toHaveBeenCalledWith('/admin/accounts/acct-maya/sessions');
		await expect(response.json()).resolves.toEqual({
			account_id: 'acct-maya',
			sessions: [
				{
					session_id: 'sess-1',
					client_label: 'Safari on iPhone',
					auth_method: 'password',
					ip_prefix: '192.168.1.0/24',
					created_at: '2026-12-08T19:10:00+00:00',
					last_seen_at: '2026-12-09T08:30:00+00:00',
					idle_expires_at: '2026-12-16T08:30:00+00:00',
					absolute_expires_at: '2027-01-07T19:10:00+00:00'
				}
			]
		});
	});

	it('rejects empty accountId with 400 and maps upstream engine errors', async () => {
		const bad = await GET({ params: { accountId: '   ' } } as never);
		expect(bad.status).toBe(400);
		expect(engine).not.toHaveBeenCalled();

		engine.mockRejectedValueOnce(new EngineError('Administrator access required', 403));
		const forbidden = await GET({ params: { accountId: 'acct-maya' } } as never);
		expect(forbidden.status).toBe(403);
		await expect(forbidden.json()).resolves.toEqual({
			message: 'Administrator access required'
		});
	});
});
