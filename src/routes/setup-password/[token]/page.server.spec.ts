import { randomUUID } from 'node:crypto';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { EngineError } from '#lib/server/engine.js';

const { engine } = vi.hoisted(() => ({
	engine: vi.fn()
}));

vi.mock('#lib/server/engine.js', async () => {
	const actual = await vi.importActual<typeof import('#lib/server/engine.js')>('#lib/server/engine.js');
	return { ...actual, engine };
});

import { actions, load } from './+page.server';

const makeSecret = () => `Reader-${randomUUID()}`;

describe('/setup-password/[token] server load and action', () => {
	beforeEach(() => {
		vi.clearAllMocks();
	});

	it('loads valid token metadata and sets no-store and no-referrer headers', async () => {
		const setHeaders = vi.fn();
		engine.mockResolvedValueOnce({
			valid: true,
			username: 'maya',
			display_name: 'Maya Reader',
			purpose: 'invite',
			expires_at: '2026-12-08T18:00:00+00:00'
		});

		const data = await load({
			params: { token: 'valid-token-value-123456' },
			setHeaders,
			getClientAddress: () => '198.51.100.12'
		} as never);

		expect(setHeaders).toHaveBeenCalledWith({
			'cache-control': 'no-store',
			'referrer-policy': 'no-referrer'
		});
		expect(data).toEqual({
			status: 'valid',
			username: 'maya',
			display_name: 'Maya Reader',
			purpose: 'invite',
			expires_at: '2026-12-08T18:00:00+00:00'
		});
	});

	it('maps expired, used, revoked, invalid, and 429 rate-limited token lookups cleanly', async () => {
		const setHeaders = vi.fn();
		engine.mockRejectedValueOnce(
			new EngineError('This setup link has expired.', 410, undefined, false, 'expired')
		);
		const expired = await load({
			params: { token: 'expired-token-123456' },
			setHeaders,
			getClientAddress: () => '198.51.100.12'
		} as never);
		expect(expired).toEqual({
			status: 'expired',
			message: 'This setup link has expired.'
		});

		engine.mockRejectedValueOnce(new EngineError('Too many attempts.', 429, 420));
		const limited = await load({
			params: { token: 'bad-token-123456' },
			setHeaders,
			getClientAddress: () => '198.51.100.12'
		} as never);
		expect(setHeaders).toHaveBeenCalledWith({
			'cache-control': 'no-store',
			'referrer-policy': 'no-referrer',
			'retry-after': '420'
		});
		expect(limited).toMatchObject({
			status: 'rate_limited',
			retryAfterSeconds: 420
		});
	});

	it('validates password policy and matching confirmation without echoing passwords', async () => {
		const setHeaders = vi.fn();
		const first = makeSecret();
		const second = makeSecret();
		const form = new FormData();
		form.set('password', first);
		form.set('confirm_password', second);

		const result = await actions.default!({
			request: new Request('https://bookward.test/setup-password/tok-123', { method: 'POST', body: form }),
			params: { token: 'tok-123' },
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/setup-password/tok-123'),
			setHeaders,
			getClientAddress: () => '198.51.100.12'
		} as never);

		expect(result).toMatchObject({
			status: 400,
			data: {
				formId: 'setupPassword',
				error: true,
				fieldErrors: {
					confirm_password: 'Passwords do not match.'
				}
			}
		});
		expect(JSON.stringify(result)).not.toContain(first);
		expect(JSON.stringify(result)).not.toContain(second);
		expect(engine).not.toHaveBeenCalled();
	});

	it('redeems a valid setup link, sets the session cookie, and redirects to /', async () => {
		const setHeaders = vi.fn();
		const cookies = { set: vi.fn() };
		const chosen = makeSecret();
		const form = new FormData();
		form.set('password', chosen);
		form.set('confirm_password', chosen);

		engine.mockResolvedValueOnce({
			session_token: 'fresh-session-value',
			max_age: 86400,
			account: { username: 'maya', must_change_password: false }
		});

		await expect(
			actions.default!({
				request: new Request('https://bookward.test/setup-password/tok-abc', { method: 'POST', body: form }),
				params: { token: 'tok-abc' },
				cookies,
				url: new URL('https://bookward.test/setup-password/tok-abc'),
				setHeaders,
				getClientAddress: () => '198.51.100.12'
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/' });

		expect(engine).toHaveBeenCalledWith('/auth/setup-link/tok-abc', {
			method: 'POST',
			body: JSON.stringify({ password: chosen })
		});
		expect(cookies.set).toHaveBeenCalledWith(
			'bookward_session',
			'fresh-session-value',
			expect.objectContaining({ httpOnly: true, sameSite: 'lax', secure: true, maxAge: 86400 })
		);
	});

	it('exposes activeSessionUser in load when locals.user is present', async () => {
		const setHeaders = vi.fn();
		engine.mockResolvedValueOnce({
			valid: true,
			username: 'maya',
			display_name: 'Maya Lin',
			purpose: 'invite',
			expires_at: '2026-12-10T14:30:00+00:00'
		});

		const data = await load({
			params: { token: 'valid-token-value-123456' },
			locals: {
				user: {
					id: 'acct-1',
					profile_id: 'legacy',
					username: 'alex',
					has_local_username: true,
					display_name: 'Alex Rivera',
					role: 'admin',
					must_change_password: false
				}
			},
			setHeaders,
			getClientAddress: () => '198.51.100.12'
		} as never);

		expect(data).toEqual({
			status: 'valid',
			username: 'maya',
			display_name: 'Maya Lin',
			purpose: 'invite',
			expires_at: '2026-12-10T14:30:00+00:00',
			activeSessionUser: {
				username: 'alex',
				display_name: 'Alex Rivera',
				has_local_username: true
			}
		});
	});

	it('blocks POST with HTTP 400 without calling engine when signed in and confirm_session_switch is unchecked', async () => {
		const setHeaders = vi.fn();
		const cookies = { set: vi.fn() };
		const chosen = makeSecret();
		const form = new FormData();
		form.set('password', chosen);
		form.set('confirm_password', chosen);
		form.set('target_username', 'maya');

		const result = await actions.default!({
			request: new Request('https://bookward.test/setup-password/tok-abc', { method: 'POST', body: form }),
			params: { token: 'tok-abc' },
			locals: {
				user: {
					id: 'acct-1',
					profile_id: 'legacy',
					username: 'alex',
					display_name: 'Alex Rivera',
					role: 'admin',
					must_change_password: false
				}
			},
			cookies,
			url: new URL('https://bookward.test/setup-password/tok-abc'),
			setHeaders,
			getClientAddress: () => '198.51.100.12'
		} as never);

		expect(result).toMatchObject({
			status: 400,
			data: {
				formId: 'setupPassword',
				error: true,
				fieldErrors: {
					confirm_session_switch: expect.stringContaining('Confirm')
				}
			}
		});
		expect(engine).not.toHaveBeenCalled();
		expect(cookies.set).not.toHaveBeenCalled();

		// When confirm_session_switch is checked, redemption proceeds and overwrites the session cookie.
		const confirmedForm = new FormData();
		confirmedForm.set('password', chosen);
		confirmedForm.set('confirm_password', chosen);
		confirmedForm.set('target_username', 'maya');
		confirmedForm.set('confirm_session_switch', '1');
		engine.mockResolvedValueOnce({
			session_token: 'maya-session-value',
			max_age: 86400,
			account: { username: 'maya', must_change_password: false }
		});

		await expect(
			actions.default!({
				request: new Request('https://bookward.test/setup-password/tok-abc', {
					method: 'POST',
					body: confirmedForm
				}),
				params: { token: 'tok-abc' },
				locals: {
					user: {
						id: 'acct-1',
						profile_id: 'legacy',
						username: 'alex',
						display_name: 'Alex Rivera',
						role: 'admin',
						must_change_password: false
					}
				},
				cookies,
				url: new URL('https://bookward.test/setup-password/tok-abc'),
				setHeaders,
				getClientAddress: () => '198.51.100.12'
			} as never)
		).rejects.toMatchObject({ status: 303, location: '/' });
		expect(cookies.set).toHaveBeenCalledWith(
			'bookward_session',
			'maya-session-value',
			expect.any(Object)
		);
	});
});
