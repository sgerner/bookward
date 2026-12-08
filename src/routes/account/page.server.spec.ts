import { randomUUID } from 'node:crypto';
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
import {
	currentClientIp,
	currentSessionToken,
	withSessionToken
} from '#lib/server/request-context.js';
import { actions, load } from './+page.server';

describe('account page loader', () => {
	beforeEach(() => engine.mockReset());
	afterEach(() => engine.mockReset());

	it('throws HTTP 503 instead of redirecting when hooks report an engine outage', async () => {
		await expect(
			load({
				locals: { engineUnavailable: true },
				url: new URL('https://bookward.test/account')
			} as never)
		).rejects.toMatchObject({ status: 503 });
		expect(engine).not.toHaveBeenCalled();
	});

	it('converts upstream engine errors during account loading to HTTP 503', async () => {
		engine.mockImplementation(async () => {
			throw new Error('upstream offline');
		});

		await expect(
			load({
				locals: {
					user: {
						id: 'alice',
						profile_id: 'alice-profile',
						username: 'alice',
						display_name: 'Alice',
						role: 'user',
						must_change_password: false
					}
				},
				url: new URL('https://bookward.test/account')
			} as never)
		).rejects.toMatchObject({ status: 503 });
	});

	it('preserves forcePasswordChange and staleProfile recovery state when returning from failed OIDC links', async () => {
		await expect(
			load({
				locals: { engineUnavailable: true },
				url: new URL('https://bookward.test/account?link_error=1')
			} as never)
		).rejects.toMatchObject({ status: 503 });

		engine
			.mockResolvedValueOnce({
				password_enabled: true,
				has_local_username: true,
				enrollment_verified: false,
				oidc_identities: []
			})
			.mockResolvedValueOnce({ oidc_enabled: true })
			.mockResolvedValueOnce({ sessions: [] });

		const staleLoaded = await load({
			locals: {
				user: {
					id: 'alice',
					profile_id: 'alice-profile',
					username: 'alice',
					display_name: 'Alice',
					role: 'user',
					must_change_password: false
				}
			},
			url: new URL('https://bookward.test/account?stale_profile=1')
		} as never);

		expect(staleLoaded).toMatchObject({
			staleProfile: true,
			linkError: false
		});

		engine
			.mockResolvedValueOnce({
				password_enabled: true,
				has_local_username: true,
				enrollment_verified: false,
				oidc_identities: []
			})
			.mockResolvedValueOnce({ oidc_enabled: true })
			.mockResolvedValueOnce({ sessions: [] });

		const forcedLoaded = await load({
			locals: {
				user: {
					id: 'alice',
					profile_id: 'alice-profile',
					username: 'alice',
					display_name: 'Alice',
					role: 'user',
					must_change_password: true
				}
			},
			url: new URL('https://bookward.test/account?link_error=conflict')
		} as never);

		expect(forcedLoaded).toMatchObject({
			forcePasswordChange: true,
			linkError: 'conflict',
			staleProfile: false
		});
	});
});

const makeLongInput = () => randomUUID();
const makeShortInput = () => randomUUID().slice(0, 8);

function makeRequest(fields: Record<string, string>, origin = 'https://bookward.test') {
	const body = new URLSearchParams(fields);
	return new Request(`${origin}/account`, {
		method: 'POST',
		headers: { 'content-type': 'application/x-www-form-urlencoded' },
		body
	});
}

function assertNoPasswordEcho(result: unknown, ...submittedValues: string[]) {
	const payload = (result as { data?: Record<string, unknown> })?.data ?? result;
	expect(payload).not.toHaveProperty('password');
	expect(payload).not.toHaveProperty('current_password');
	expect(payload).not.toHaveProperty('new_password');
	if (payload && typeof payload === 'object' && 'values' in payload && payload.values) {
		expect(payload.values).not.toHaveProperty('password');
		expect(payload.values).not.toHaveProperty('current_password');
		expect(payload.values).not.toHaveProperty('new_password');
	}
	const serialized = JSON.stringify(result);
	for (const value of submittedValues) {
		if (value) expect(serialized).not.toContain(value);
	}
}

describe('account page server', () => {
	beforeEach(() => {
		engine.mockReset();
	});

	it('returns scoped fieldErrors for missing current password and short new password without echoing passwords', async () => {
		const shortCandidate = makeShortInput();
		const body = new FormData();
		body.set('current_password', '');
		body.set('new_password', shortCandidate);
		const result = await actions.changePassword!({
			request: new Request('https://bookward.test/account', { method: 'POST', body }),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/account')
		} as never);

		expect(result).toMatchObject({
			status: 400,
			data: {
				formId: 'changePassword',
				error: true,
				fieldErrors: {
					current_password: 'Enter your current password.',
					new_password: 'Use a password between 12 and 1024 characters.'
				}
			}
		});
		assertNoPasswordEcho(result, shortCandidate);
		expect(engine).not.toHaveBeenCalled();
	});

	it('allows setting a first local password without current_password when password_enabled is false', async () => {
		const shortCandidate = makeShortInput();
		const body = new FormData();
		body.set('new_password', shortCandidate);
		const result = await actions.changePassword!({
			request: new Request('https://bookward.test/account', { method: 'POST', body }),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/account')
		} as never);

		expect(result).toMatchObject({
			status: 400,
			data: {
				formId: 'changePassword',
				fieldErrors: {
					new_password: 'Use a password between 12 and 1024 characters.'
				}
			}
		});
		expect((result as { data: { fieldErrors: Record<string, string> } }).data.fieldErrors).not.toHaveProperty('current_password');
		assertNoPasswordEcho(result, shortCandidate);
	});

	it('rejects mismatched confirm_password on changePassword without calling engine or echoing passwords', async () => {
		const currentCandidate = makeLongInput();
		const nextCandidate = makeLongInput();
		const mismatchCandidate = makeLongInput();
		const body = new FormData();
		body.set('current_password', currentCandidate);
		body.set('new_password', nextCandidate);
		body.set('confirm_password', mismatchCandidate);

		const result = await actions.changePassword!({
			request: new Request('https://bookward.test/account', { method: 'POST', body }),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/account')
		} as never);

		expect(result).toMatchObject({
			status: 400,
			data: {
				formId: 'changePassword',
				error: true,
				fieldErrors: {
					confirm_password: 'Passwords do not match.'
				}
			}
		});
		assertNoPasswordEcho(result, currentCandidate, nextCandidate);
		assertNoPasswordEcho(result, mismatchCandidate);
		expect(engine).not.toHaveBeenCalled();
	});

	it('maps engine current-password rejection to current_password fieldErrors and never echoes passwords', async () => {
		engine.mockRejectedValueOnce(new EngineError('Current password is incorrect.', 401));
		const currentCandidate = makeLongInput();
		const nextCandidate = makeLongInput();
		const body = new FormData();
		body.set('current_password', currentCandidate);
		body.set('new_password', nextCandidate);
		body.set('confirm_password', nextCandidate);
		const result = await actions.changePassword!({
			request: new Request('https://bookward.test/account', { method: 'POST', body }),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/account')
		} as never);

		expect(result).toMatchObject({
			status: 401,
			data: {
				formId: 'changePassword',
				fieldErrors: {
					current_password: 'Current password is incorrect.'
				}
			}
		});
		assertNoPasswordEcho(result, currentCandidate, nextCandidate);
	});

	it('normalizes unlink formId to "unlink" across validation, engine-error, and success branches', async () => {
		const invalidBody = new FormData();
		invalidBody.set('id', '0');
		const invalidResult = await actions.unlink!({
			request: new Request('https://bookward.test/account', { method: 'POST', body: invalidBody })
		} as never);
		expect(invalidResult).toMatchObject({
			status: 400,
			data: {
				formId: 'unlink',
				error: true,
				message: 'Choose a valid login method.'
			}
		});

		engine.mockRejectedValueOnce(
			new EngineError('Add a password before removing the last sign-in method.', 400)
		);
		const errorBody = new FormData();
		errorBody.set('id', '7');
		const errorResult = await actions.unlink!({
			request: new Request('https://bookward.test/account', { method: 'POST', body: errorBody })
		} as never);
		expect(errorResult).toMatchObject({
			status: 400,
			data: {
				formId: 'unlink',
				error: true,
				message: 'Add a password before removing the last sign-in method.'
			}
		});

		engine.mockResolvedValueOnce({});
		const okBody = new FormData();
		okBody.set('id', '7');
		const okResult = await actions.unlink!({
			request: new Request('https://bookward.test/account', { method: 'POST', body: okBody })
		} as never);
		expect(okResult).toEqual({
			formId: 'unlink',
			message: 'SSO login disconnected.'
		});
	});

	it('updates the active request-context session token and forwards client IP when rotating passwords', async () => {
		let seenClientIp: string | undefined;
		engine.mockImplementationOnce(async () => {
			seenClientIp = currentClientIp();
			return { session_token: 'rotated-session', max_age: 3600 };
		});
		const cookiesSet = vi.fn();
		const locals = {
			user: {
				id: 1,
				username: 'reader',
				role: 'user',
				profile_id: 'reader',
				must_change_password: true
			}
		};
		const currentCandidate = makeLongInput();
		const nextCandidate = makeLongInput();
		const form = new FormData();
		form.set('current_password', currentCandidate);
		form.set('new_password', nextCandidate);
		form.set('confirm_password', nextCandidate);

		await withSessionToken('old-session', async () => {
			await expect(
				actions.changePassword({
					request: new Request('https://bookward.test/account?/changePassword', {
						method: 'POST',
						body: form
					}),
					cookies: { set: cookiesSet },
					locals,
					url: new URL('https://bookward.test/account?force_password_change=1'),
					getClientAddress: () => '198.51.100.42'
				} as never)
			).rejects.toMatchObject({
				status: 303,
				location: '/'
			});

			expect(seenClientIp).toBe('198.51.100.42');
			expect(currentSessionToken()).toBe('rotated-session');
			expect(locals.user.must_change_password).toBe(false);
		});

		expect(cookiesSet).toHaveBeenCalledWith(
			'bookward_session',
			'rotated-session',
			expect.objectContaining({ maxAge: 3600, path: '/' })
		);
	});

	it('displays remaining wait time and sets Retry-After on HTTP 429 session lockouts', async () => {
		engine.mockRejectedValue(
			new EngineError('Too many failed password attempts.', 429, 720)
		);
		const setHeaders = vi.fn();
		const currentCandidate = makeLongInput();
		const nextCandidate = makeLongInput();
		const form = new FormData();
		form.set('current_password', currentCandidate);
		form.set('new_password', nextCandidate);
		form.set('confirm_password', nextCandidate);

		const result = await actions.changePassword({
			request: new Request('https://bookward.test/account?/changePassword', {
				method: 'POST',
				body: form
			}),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/account?force_password_change=1'),
			setHeaders,
			getClientAddress: () => '198.51.100.42'
		} as never);

		expect(setHeaders).toHaveBeenCalledWith({ 'retry-after': '720' });
		expect(result).toMatchObject({
			status: 429,
			data: {
				formId: 'changePassword',
				error: true,
				rateLimited: true,
				retryAfterSeconds: 720,
				fieldErrors: {},
				message: expect.stringContaining('Wait 12 minutes')
			}
		});
		assertNoPasswordEcho(result, currentCandidate, nextCandidate);
	});

	it('applies Secure cookie flags from the request URL when rotating the session on password change', async () => {
		engine.mockResolvedValue({ session_token: 'rotated-session', max_age: 7200 });
		const httpCookies = { set: vi.fn() };
		const oldCandidate = makeLongInput();
		const newCandidate = makeLongInput();
		const form = new URLSearchParams({
			current_password: oldCandidate,
			new_password: newCandidate,
			confirm_password: newCandidate
		});

		await actions.changePassword!({
			request: new Request('http://127.0.0.1:3000/account?/changePassword', {
				method: 'POST',
				headers: { 'content-type': 'application/x-www-form-urlencoded' },
				body: form
			}),
			cookies: httpCookies,
			url: new URL('http://127.0.0.1:3000/account')
		} as never);

		expect(httpCookies.set).toHaveBeenCalledWith('bookward_session', 'rotated-session', {
			httpOnly: true,
			secure: false,
			sameSite: 'lax',
			path: '/',
			maxAge: 7200
		});

		const httpsCookies = { set: vi.fn() };
		await actions.changePassword!({
			request: new Request('https://books.example.com/account?/changePassword', {
				method: 'POST',
				headers: { 'content-type': 'application/x-www-form-urlencoded' },
				body: form
			}),
			cookies: httpsCookies,
			url: new URL('https://books.example.com/account')
		} as never);

		expect(httpsCookies.set).toHaveBeenCalledWith(
			'bookward_session',
			'rotated-session',
			expect.objectContaining({ secure: true, path: '/' })
		);
	});

	it('propagates enrollment verification state for SSO-only accounts while hiding surrogate usernames', async () => {
		engine
			.mockResolvedValueOnce({
				password_enabled: false,
				has_local_username: false,
				enrollment_verified: true,
				oidc_identities: [{ id: 1, issuer: 'https://idp.example', email: 'sso@example.test', created_at: '2026-10-01T00:00:00Z' }]
			})
			.mockResolvedValueOnce({ oidc_enabled: true });

		const loaded = await load({
			locals: {
				user: {
					id: 'sso-1',
					profile_id: 'sso-profile',
					username: 'oidc:1234567890abcdef',
					has_local_username: false,
					display_name: 'SSO Reader',
					role: 'user',
					must_change_password: false
				}
			},
			url: new URL('https://bookward.test/account?enroll=1')
		} as never);

		expect(loaded).toMatchObject({
			user: { username: '', has_local_username: false },
			enrollmentVerified: true,
			enrollConfirmed: true,
			enrollError: false
		});

		engine
			.mockResolvedValueOnce({
				password_enabled: true,
				has_local_username: true,
				enrollment_verified: false,
				oidc_identities: []
			})
			.mockResolvedValueOnce({ oidc_enabled: true });
		const conflictLoaded = await load({
			locals: {
				user: {
					id: 'local-1',
					profile_id: 'local-profile',
					username: 'reader',
					has_local_username: true,
					display_name: 'Reader',
					role: 'user',
					must_change_password: false
				}
			},
			url: new URL('https://bookward.test/account?link_error=conflict&enroll_error=stale_auth')
		} as never);
		expect(conflictLoaded).toMatchObject({
			linkError: 'conflict',
			enrollError: 'stale_auth'
		});

		engine
			.mockResolvedValueOnce({
				password_enabled: true,
				has_local_username: true,
				enrollment_verified: false,
				oidc_identities: []
			})
			.mockResolvedValueOnce({ oidc_enabled: true });
		const fallbackLoaded = await load({
			locals: {
				user: {
					id: 'local-1',
					profile_id: 'local-profile',
					username: 'reader',
					has_local_username: true,
					display_name: 'Reader',
					role: 'user',
					must_change_password: false
				}
			},
			url: new URL('https://bookward.test/account?link_error=unexpected&enroll_error=unknown')
		} as never);
		expect(fallbackLoaded).toMatchObject({
			linkError: '1',
			enrollError: '1'
		});
	});

	it('preserves legacy oidc:-prefixed local accounts when has_local_username is true', async () => {
		engine
			.mockResolvedValueOnce({
				password_enabled: true,
				has_local_username: true,
				enrollment_verified: false,
				oidc_identities: []
			})
			.mockResolvedValueOnce({ oidc_enabled: false });

		const loaded = await load({
			locals: {
				user: {
					id: 'legacy-1',
					profile_id: 'legacy-profile',
					username: 'oidc:legacy-reader',
					has_local_username: true,
					display_name: 'Legacy Reader',
					role: 'user',
					must_change_password: false
				}
			},
			url: new URL('https://bookward.test/account')
		} as never);

		expect(loaded).toMatchObject({
			user: { username: 'oidc:legacy-reader', has_local_username: true },
			enrollmentVerified: false
		});

		const cookies = { set: vi.fn() };
		const currentCandidate = makeLongInput();
		const updatedCandidate = makeLongInput();
		engine.mockResolvedValueOnce({ session_token: 'rotated-legacy-session', max_age: 86400 });
		const updated = await actions.changePassword!({
			request: new Request('https://bookward.test/account?/changePassword', {
				method: 'POST',
				headers: { 'content-type': 'application/x-www-form-urlencoded' },
				body: new URLSearchParams({
					current_password: currentCandidate,
					new_password: updatedCandidate,
					confirm_password: updatedCandidate
				})
			}),
			cookies,
			url: new URL('https://bookward.test/account?/changePassword'),
			locals: {
				user: {
					id: 'legacy-1',
					profile_id: 'legacy-profile',
					username: 'oidc:legacy-reader',
					has_local_username: true,
					display_name: 'Legacy Reader',
					role: 'user',
					must_change_password: false
				}
			}
		} as never);

		expect(updated).toEqual({ formId: 'changePassword', message: 'Password updated.' });
		expect(engine).toHaveBeenLastCalledWith(
			'/auth/password/change',
			expect.objectContaining({
				method: 'POST',
				body: JSON.stringify({
					current_password: currentCandidate,
					new_password: updatedCandidate
				})
			})
		);
	});

	it('requires a non-oidc username when an SSO-only account enrolls a local password', async () => {
		const cookies = { set: vi.fn() };
		const enrolledCandidate = makeLongInput();
		const ssoLocals = {
			user: {
				id: 'sso-1',
				profile_id: 'sso-profile',
				username: 'oidc:1234567890abcdef',
				has_local_username: false,
				display_name: 'SSO Reader',
				role: 'user',
				must_change_password: false
			}
		};

		const missingUsername = await actions.changePassword!({
			request: new Request('https://bookward.test/account?/changePassword', {
				method: 'POST',
				headers: { 'content-type': 'application/x-www-form-urlencoded' },
				body: new URLSearchParams({
					new_password: enrolledCandidate,
					confirm_password: enrolledCandidate
				})
			}),
			cookies,
			url: new URL('https://bookward.test/account?/changePassword'),
			locals: ssoLocals
		} as never);
		expect(missingUsername).toMatchObject({
			status: 400,
			data: {
				formId: 'changePassword',
				fieldErrors: { username: 'Choose a username for local sign-in.' },
				values: { username: '' }
			}
		});
		assertNoPasswordEcho(missingUsername, enrolledCandidate);

		const reservedUsername = await actions.changePassword!({
			request: new Request('https://bookward.test/account?/changePassword', {
				method: 'POST',
				headers: { 'content-type': 'application/x-www-form-urlencoded' },
				body: new URLSearchParams({
					username: 'oidc:custom',
					new_password: enrolledCandidate,
					confirm_password: enrolledCandidate
				})
			}),
			cookies,
			url: new URL('https://bookward.test/account?/changePassword'),
			locals: ssoLocals
		} as never);
		expect(reservedUsername).toMatchObject({
			status: 400,
			data: {
				formId: 'changePassword',
				fieldErrors: { username: "Usernames cannot start with 'oidc:'." },
				values: { username: 'oidc:custom' }
			}
		});
		assertNoPasswordEcho(reservedUsername, enrolledCandidate);

		let seenEnrollmentIp: string | undefined;
		let seenEnrollmentSession: string | undefined;
		engine.mockImplementationOnce(async () => {
			seenEnrollmentIp = currentClientIp();
			seenEnrollmentSession = currentSessionToken();
			return { session_token: 'enrolled-session', max_age: 86400 };
		});
		const enrolled = await withSessionToken('sso-session-token', () =>
			actions.changePassword!({
				request: new Request('https://bookward.test/account?/changePassword', {
					method: 'POST',
					headers: { 'content-type': 'application/x-www-form-urlencoded' },
					body: new URLSearchParams({
						username: 'chosen-reader',
						new_password: enrolledCandidate,
						confirm_password: enrolledCandidate
					})
				}),
				cookies,
				url: new URL('https://bookward.test/account?/changePassword'),
				locals: { ...ssoLocals, user: { ...ssoLocals.user } },
				getClientAddress: () => '198.51.100.55'
			} as never)
		);

		expect(enrolled).toEqual({ formId: 'changePassword', message: 'Password updated.' });
		expect(seenEnrollmentIp).toBe('198.51.100.55');
		expect(seenEnrollmentSession).toBe('sso-session-token');
		expect(engine).toHaveBeenCalledWith(
			'/auth/password/change',
			expect.objectContaining({
				method: 'POST',
				body: JSON.stringify({
					username: 'chosen-reader',
					current_password: '',
					new_password: enrolledCandidate
				})
			})
		);

		engine.mockRejectedValueOnce(new EngineError('Username is already taken.', 409));
		const conflictResult = await actions.changePassword!({
			request: new Request('https://bookward.test/account?/changePassword', {
				method: 'POST',
				headers: { 'content-type': 'application/x-www-form-urlencoded' },
				body: new URLSearchParams({
					username: 'chosen-reader',
					new_password: enrolledCandidate,
					confirm_password: enrolledCandidate
				})
			}),
			cookies,
			url: new URL('https://bookward.test/account?/changePassword'),
			locals: ssoLocals
		} as never);
		expect(conflictResult).toMatchObject({
			status: 409,
			data: {
				formId: 'changePassword',
				error: true,
				message: 'Username is already taken.',
				fieldErrors: { username: 'Username is already taken.' },
				values: { username: 'chosen-reader' }
			}
		});
		assertNoPasswordEcho(conflictResult, enrolledCandidate);

		const ssoLockoutHeaders = vi.fn();
		engine.mockRejectedValueOnce(new EngineError('Too many failed attempts.', 429, 300));
		const ssoLockoutResult = await actions.changePassword!({
			request: new Request('https://bookward.test/account?/changePassword', {
				method: 'POST',
				headers: { 'content-type': 'application/x-www-form-urlencoded' },
				body: new URLSearchParams({
					username: 'chosen-reader',
					new_password: enrolledCandidate,
					confirm_password: enrolledCandidate
				})
			}),
			cookies,
			url: new URL('https://bookward.test/account?/changePassword'),
			locals: ssoLocals,
			setHeaders: ssoLockoutHeaders,
			getClientAddress: () => '198.51.100.55'
		} as never);
		expect(ssoLockoutHeaders).toHaveBeenCalledWith({ 'retry-after': '300' });
		expect(ssoLockoutResult).toMatchObject({
			status: 429,
			data: {
				formId: 'changePassword',
				error: true,
				rateLimited: true,
				retryAfterSeconds: 300,
				fieldErrors: {},
				values: { username: 'chosen-reader' },
				message: expect.stringContaining('Wait 5 minutes')
			}
		});
		assertNoPasswordEcho(ssoLockoutResult, enrolledCandidate);

		engine.mockRejectedValueOnce(
			new EngineError("Bookward's recommendation engine is unavailable.", 503)
		);
		const ssoOutageResult = await actions.changePassword!({
			request: new Request('https://bookward.test/account?/changePassword', {
				method: 'POST',
				headers: { 'content-type': 'application/x-www-form-urlencoded' },
				body: new URLSearchParams({
					username: 'chosen-reader',
					new_password: enrolledCandidate,
					confirm_password: enrolledCandidate
				})
			}),
			cookies,
			url: new URL('https://bookward.test/account?/changePassword'),
			locals: ssoLocals
		} as never);
		expect(ssoOutageResult).toMatchObject({
			status: 503,
			data: {
				formId: 'changePassword',
				error: true,
				fieldErrors: {},
				values: { username: 'chosen-reader' }
			}
		});
		assertNoPasswordEcho(ssoOutageResult, enrolledCandidate);
	});

	it('requires typed RESET before calling the engine history reset endpoint', async () => {
		const readerCandidate = makeLongInput();
		const rejected = await actions.resetHistory!({
			request: makeRequest({ current_password: readerCandidate, confirm: 'reset' })
		} as never);
		expect(rejected).toMatchObject({
			status: 400,
			data: {
				formId: 'resetHistory',
				error: true,
				message: expect.stringContaining('RESET'),
				fieldErrors: {
					confirm: 'Type RESET to confirm resetting your reading history.'
				}
			}
		});
		assertNoPasswordEcho(rejected, readerCandidate);
		expect(engine).not.toHaveBeenCalled();

		const bothInvalid = await actions.resetHistory!({
			request: makeRequest({ current_password: '', confirm: 'reset' })
		} as never);
		expect(bothInvalid).toMatchObject({
			status: 400,
			data: {
				formId: 'resetHistory',
				error: true,
				message: 'Type RESET to confirm resetting your reading history.',
				fieldErrors: {
					confirm: 'Type RESET to confirm resetting your reading history.',
					current_password: 'Enter your current password.'
				}
			}
		});

		let seenResetIp: string | undefined;
		let seenResetSession: string | undefined;
		engine.mockImplementationOnce(async () => {
			seenResetIp = currentClientIp();
			seenResetSession = currentSessionToken();
			return { reset: true, reads_removed: 4 };
		});
		const ok = await withSessionToken('reader-session', () =>
			actions.resetHistory!({
				request: makeRequest({ current_password: readerCandidate, confirm: 'RESET' }),
				getClientAddress: () => '198.51.100.61'
			} as never)
		);
		expect(seenResetIp).toBe('198.51.100.61');
		expect(seenResetSession).toBe('reader-session');
		expect(engine).toHaveBeenCalledWith(
			'/auth/account/reset-history',
			{
				method: 'POST',
				body: JSON.stringify({ current_password: readerCandidate, confirm: 'RESET' })
			},
			600_000
		);
		expect(ok).toEqual({
			formId: 'resetHistory',
			message: 'Reading history and recommendation evidence were reset.'
		});

		const resetHeaders = vi.fn();
		const lockoutCandidate = makeLongInput();
		engine.mockRejectedValueOnce(new EngineError('Too many failed attempts.', 429, 600));
		const resetLockout = await actions.resetHistory!({
			request: makeRequest({ current_password: lockoutCandidate, confirm: 'RESET' }),
			setHeaders: resetHeaders,
			getClientAddress: () => '198.51.100.61'
		} as never);
		expect(resetHeaders).toHaveBeenCalledWith({ 'retry-after': '600' });
		expect(resetLockout).toMatchObject({
			status: 429,
			data: {
				formId: 'resetHistory',
				error: true,
				rateLimited: true,
				retryAfterSeconds: 600,
				fieldErrors: {},
				message: expect.stringContaining('Wait 10 minutes')
			}
		});
		assertNoPasswordEcho(resetLockout, lockoutCandidate);
	});

	it('requires typed DELETE, clears bookward_session with URL Secure flags, and redirects to /login?manual=1 on self-deletion', async () => {
		const cookies = { delete: vi.fn() };
		const httpsUrl = new URL('https://bookward.test/account');
		const readerCandidate = makeLongInput();
		const ownerCandidate = makeLongInput();
		const deferredCandidate = makeLongInput();
		const lockoutCandidate = makeLongInput();
		const missingConfirm = await actions.deleteAccount!({
			request: makeRequest({ current_password: readerCandidate, confirm: 'NO' }),
			cookies,
			url: httpsUrl
		} as never);
		expect(missingConfirm).toMatchObject({
			status: 400,
			data: {
				formId: 'deleteAccount',
				error: true,
				message: expect.stringContaining('DELETE'),
				fieldErrors: {
					confirm: 'Type DELETE to confirm deleting your account.'
				}
			}
		});
		assertNoPasswordEcho(missingConfirm, readerCandidate);
		expect(cookies.delete).not.toHaveBeenCalled();

		const bothInvalid = await actions.deleteAccount!({
			request: makeRequest({ current_password: '', confirm: 'NO' }),
			cookies,
			url: httpsUrl
		} as never);
		expect(bothInvalid).toMatchObject({
			status: 400,
			data: {
				formId: 'deleteAccount',
				error: true,
				message: 'Type DELETE to confirm deleting your account.',
				fieldErrors: {
					confirm: 'Type DELETE to confirm deleting your account.',
					current_password: 'Enter your current password.'
				}
			}
		});
		expect(cookies.delete).not.toHaveBeenCalled();

		const deleteHeaders = vi.fn();
		engine.mockRejectedValueOnce(new EngineError('Too many failed attempts.', 429, 540));
		const deleteLockout = await actions.deleteAccount!({
			request: makeRequest({ current_password: lockoutCandidate, confirm: 'DELETE' }),
			cookies,
			url: httpsUrl,
			setHeaders: deleteHeaders,
			getClientAddress: () => '198.51.100.77'
		} as never);
		expect(deleteHeaders).toHaveBeenCalledWith({ 'retry-after': '540' });
		expect(deleteLockout).toMatchObject({
			status: 429,
			data: {
				formId: 'deleteAccount',
				error: true,
				rateLimited: true,
				retryAfterSeconds: 540,
				fieldErrors: {},
				message: expect.stringContaining('Wait 9 minutes')
			}
		});
		assertNoPasswordEcho(deleteLockout, lockoutCandidate);
		expect(cookies.delete).not.toHaveBeenCalled();

		engine.mockRejectedValueOnce(
			new EngineError('The installation must retain an active administrator', 400)
		);
		const soleAdmin = await actions.deleteAccount!({
			request: makeRequest({ current_password: ownerCandidate, confirm: 'DELETE' }),
			cookies,
			url: httpsUrl
		} as never);
		expect(soleAdmin).toMatchObject({
			status: 400,
			data: {
				formId: 'deleteAccount',
				error: true,
				message: 'The installation must retain an active administrator',
				fieldErrors: {}
			}
		});
		assertNoPasswordEcho(soleAdmin, ownerCandidate);
		expect(cookies.delete).not.toHaveBeenCalled();

		engine.mockRejectedValueOnce(
			new EngineError("Bookward's recommendation engine is unavailable.", 503, true)
		);
		const unavailable = await actions.deleteAccount!({
			request: makeRequest({
				current_password: deferredCandidate,
				confirm: 'DELETE'
			}),
			cookies,
			url: httpsUrl
		} as never);
		expect(unavailable).toMatchObject({
			status: 503,
			data: {
				formId: 'deleteAccount',
				error: true,
				message: "Bookward's recommendation engine is unavailable.",
				fieldErrors: {}
			}
		});
		assertNoPasswordEcho(unavailable, deferredCandidate);
		expect(cookies.delete).not.toHaveBeenCalled();

		engine.mockRejectedValueOnce(
			new EngineError(
				'Account access was revoked; remaining profile cleanup will finish automatically.',
				503
			)
		);
		await expect(
			actions.deleteAccount!({
				request: makeRequest({
					current_password: deferredCandidate,
					confirm: 'DELETE'
				}),
				cookies,
				url: httpsUrl
			} as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/login?manual=1&deleted=cleanup'
		});
		expect(cookies.delete).toHaveBeenCalledWith('bookward_session', {
			httpOnly: true,
			secure: true,
			sameSite: 'lax',
			path: '/'
		});
		cookies.delete.mockClear();

		let seenDeleteIp: string | undefined;
		let seenDeleteSession: string | undefined;
		engine.mockImplementationOnce(async () => {
			seenDeleteIp = currentClientIp();
			seenDeleteSession = currentSessionToken();
			return { deleted: true };
		});
		await expect(
			withSessionToken('self-delete-session', () =>
				actions.deleteAccount!({
					request: makeRequest({ current_password: readerCandidate, confirm: 'DELETE' }),
					cookies,
					url: httpsUrl,
					getClientAddress: () => '198.51.100.77'
				} as never)
			)
		).rejects.toMatchObject({
			status: 303,
			location: '/login?manual=1&deleted=1'
		});
		expect(seenDeleteIp).toBe('198.51.100.77');
		expect(seenDeleteSession).toBe('self-delete-session');
		expect(engine).toHaveBeenLastCalledWith(
			'/auth/account',
			{
				method: 'DELETE',
				body: JSON.stringify({ current_password: readerCandidate, confirm: 'DELETE' })
			},
			600_000
		);
		expect(cookies.delete).toHaveBeenCalledWith('bookward_session', {
			httpOnly: true,
			secure: true,
			sameSite: 'lax',
			path: '/'
		});
	});

	it('forwards Retry-After on HTTP 503 busy responses across account actions without clearing session cookie', async () => {
		const busyMessage = 'Password verification is busy. Try again shortly.';
		const currentCandidate = makeLongInput();
		const nextCandidate = makeLongInput();

		const pwHeaders = vi.fn();
		const pwForm = new FormData();
		pwForm.set('current_password', currentCandidate);
		pwForm.set('new_password', nextCandidate);
		pwForm.set('confirm_password', nextCandidate);
		engine.mockRejectedValueOnce(new EngineError(busyMessage, 503, 1));
		const pwBusy = await actions.changePassword!({
			request: new Request('https://bookward.test/account?/changePassword', {
				method: 'POST',
				body: pwForm
			}),
			cookies: { set: vi.fn() },
			url: new URL('https://bookward.test/account'),
			setHeaders: pwHeaders
		} as never);
		expect(pwHeaders).toHaveBeenCalledWith({ 'retry-after': '1' });
		expect(pwBusy).toMatchObject({
			status: 503,
			data: { formId: 'changePassword', error: true, message: busyMessage }
		});
		assertNoPasswordEcho(pwBusy, currentCandidate, nextCandidate);

		const resetHeaders = vi.fn();
		const resetForm = new FormData();
		resetForm.set('current_password', currentCandidate);
		resetForm.set('confirm', 'RESET');
		engine.mockRejectedValueOnce(new EngineError(busyMessage, 503, 1));
		const resetBusy = await actions.resetHistory!({
			request: new Request('https://bookward.test/account?/resetHistory', {
				method: 'POST',
				body: resetForm
			}),
			setHeaders: resetHeaders
		} as never);
		expect(resetHeaders).toHaveBeenCalledWith({ 'retry-after': '1' });
		expect(resetBusy).toMatchObject({
			status: 503,
			data: { formId: 'resetHistory', error: true, message: busyMessage }
		});

		const deleteHeaders = vi.fn();
		const deleteCookies = { delete: vi.fn() };
		const deleteForm = new FormData();
		deleteForm.set('current_password', currentCandidate);
		deleteForm.set('confirm', 'DELETE');
		engine.mockRejectedValueOnce(new EngineError(busyMessage, 503, 1));
		const deleteBusy = await actions.deleteAccount!({
			request: new Request('https://bookward.test/account?/deleteAccount', {
				method: 'POST',
				body: deleteForm
			}),
			cookies: deleteCookies,
			url: new URL('https://bookward.test/account'),
			setHeaders: deleteHeaders
		} as never);
		expect(deleteHeaders).toHaveBeenCalledWith({ 'retry-after': '1' });
		expect(deleteCookies.delete).not.toHaveBeenCalled();
		expect(deleteBusy).toMatchObject({
			status: 503,
			data: { formId: 'deleteAccount', error: true, message: busyMessage }
		});
	});

	it('loads active sessions from /auth/sessions and redirects on 401', async () => {
		const sampleSessions = [
			{
				session_id: 'sess_current_1',
				client_label: 'Firefox on macOS',
				auth_method: 'password',
				ip_prefix: '198.51.100.0/24',
				created_at: '2026-11-28T10:00:00+00:00',
				last_seen_at: '2026-11-28T12:00:00+00:00',
				expires_at: '2026-12-28T12:00:00+00:00',
				is_current: true
			},
			{
				session_id: 'sess_kobo_2',
				client_label: 'Kobo e-reader',
				auth_method: 'oidc',
				ip_prefix: '',
				created_at: '2026-11-27T08:00:00+00:00',
				last_seen_at: '2026-11-28T09:15:00+00:00',
				expires_at: '2026-12-28T09:15:00+00:00',
				is_current: false
			}
		];
		engine
			.mockResolvedValueOnce({
				password_enabled: true,
				has_local_username: true,
				enrollment_verified: false,
				oidc_identities: []
			})
			.mockResolvedValueOnce({ oidc_enabled: true })
			.mockResolvedValueOnce({ sessions: sampleSessions });

		const loaded = await load({
			locals: {
				user: {
					id: 'reader-1',
					profile_id: 'reader-profile',
					username: 'reader',
					has_local_username: true,
					display_name: 'Reader',
					role: 'user',
					must_change_password: false
				}
			},
			url: new URL('https://bookward.test/account')
		} as never);

		expect(loaded).toMatchObject({
			sessions: sampleSessions,
			oidcEnabled: true
		});
		expect(engine).toHaveBeenCalledWith('/auth/sessions');

		engine
			.mockResolvedValueOnce({
				password_enabled: true,
				has_local_username: true,
				oidc_identities: []
			})
			.mockResolvedValueOnce({ oidc_enabled: false })
			.mockRejectedValueOnce(new EngineError('Authentication required', 401));

		await expect(
			load({
				locals: {
					user: {
						id: 'reader-1',
						profile_id: 'reader-profile',
						username: 'reader',
						has_local_username: true,
						display_name: 'Reader',
						role: 'user',
						must_change_password: false
					}
				},
				url: new URL('https://bookward.test/account')
			} as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/login'
		});
	});

	it('validates and dispatches revokeSession and revokeOtherSessions actions', async () => {
		const invalidSession = await actions.revokeSession!({
			request: new Request('https://bookward.test/account?/revokeSession', {
				method: 'POST',
				headers: { 'content-type': 'application/x-www-form-urlencoded' },
				body: new URLSearchParams({ session_id: '../bad id!' })
			})
		} as never);
		expect(invalidSession).toMatchObject({
			status: 400,
			data: {
				formId: 'revokeSession',
				error: true,
				message: 'Choose a valid active session.'
			}
		});
		expect(engine).not.toHaveBeenCalled();

		engine.mockResolvedValueOnce({ revoked: true, session_id: 'sess_other_9' });
		const revokedOne = await actions.revokeSession!({
			request: new Request('https://bookward.test/account?/revokeSession', {
				method: 'POST',
				headers: { 'content-type': 'application/x-www-form-urlencoded' },
				body: new URLSearchParams({ session_id: 'sess_other_9' })
			})
		} as never);
		expect(revokedOne).toEqual({
			formId: 'revokeSession',
			message: 'Session signed out.'
		});
		expect(engine).toHaveBeenLastCalledWith('/auth/sessions/sess_other_9', {
			method: 'DELETE'
		});

		engine.mockRejectedValueOnce(
			new EngineError('Use Sign out to end your current session', 400)
		);
		const currentRejected = await actions.revokeSession!({
			request: new Request('https://bookward.test/account?/revokeSession', {
				method: 'POST',
				headers: { 'content-type': 'application/x-www-form-urlencoded' },
				body: new URLSearchParams({ session_id: 'sess_current_1' })
			})
		} as never);
		expect(currentRejected).toMatchObject({
			status: 400,
			data: {
				formId: 'revokeSession',
				error: true,
				message: 'Use Sign out to end your current session'
			}
		});

		engine.mockResolvedValueOnce({ revoked_count: 2 });
		const revokedOthers = await actions.revokeOtherSessions!({} as never);
		expect(revokedOthers).toEqual({
			formId: 'revokeOtherSessions',
			message: 'Signed out 2 other sessions.'
		});
		expect(engine).toHaveBeenLastCalledWith('/auth/sessions/revoke-others', {
			method: 'POST',
			body: '{}'
		});

		engine.mockRejectedValueOnce(new EngineError('Service unavailable', 503));
		const failedOthers = await actions.revokeOtherSessions!({} as never);
		expect(failedOthers).toMatchObject({
			status: 503,
			data: {
				formId: 'revokeOtherSessions',
				error: true,
				message: 'Service unavailable'
			}
		});
	});

	it('computes forcePasswordChange from locals.user.must_change_password and redirects forced changePassword to safe next while keeping standard updates inline', async () => {
		engine
			.mockResolvedValueOnce({
				password_enabled: true,
				has_local_username: true,
				enrollment_verified: false,
				recent_auth_verified: false,
				oidc_identities: []
			})
			.mockResolvedValueOnce({ oidc_enabled: true })
			.mockResolvedValueOnce({ sessions: [] });

		const forcedLoad = await load({
			locals: {
				user: {
					id: 'temp-1',
					profile_id: 'temp-profile',
					username: 'temp',
					has_local_username: true,
					display_name: 'Temp Reader',
					role: 'admin',
					must_change_password: true
				}
			},
			url: new URL('https://bookward.test/account?next=%2Fadmin')
		} as never);
		expect(forcedLoad).toMatchObject({
			forcePasswordChange: true,
			next: '/admin',
			recentAuthVerified: false
		});

		engine
			.mockResolvedValueOnce({
				password_enabled: true,
				has_local_username: true,
				enrollment_verified: false,
				recent_auth_verified: true,
				oidc_identities: []
			})
			.mockResolvedValueOnce({ oidc_enabled: true })
			.mockResolvedValueOnce({ sessions: [] });

		const spoofedQueryLoad = await load({
			locals: {
				user: {
					id: 'normal-1',
					profile_id: 'normal-profile',
					username: 'normal',
					has_local_username: true,
					display_name: 'Normal Reader',
					role: 'user',
					must_change_password: false
				}
			},
			url: new URL('https://bookward.test/account?force_password_change=1&next=%2F%2Fevil.example')
		} as never);
		expect(spoofedQueryLoad).toMatchObject({
			forcePasswordChange: false,
			next: '/',
			recentAuthVerified: true
		});

		const currentCandidate = makeLongInput();
		const nextCandidate = makeLongInput();
		engine.mockResolvedValueOnce({ session_token: 'forced-rotated', max_age: 3600 });
		const forcedForm = new FormData();
		forcedForm.set('current_password', currentCandidate);
		forcedForm.set('new_password', nextCandidate);
		forcedForm.set('confirm_password', nextCandidate);
		forcedForm.set('next', '/admin');
		const forcedLocals = {
			user: {
				id: 'temp-1',
				username: 'temp',
				role: 'admin',
				profile_id: 'temp-profile',
				must_change_password: true
			}
		};

		await expect(
			actions.changePassword({
				request: new Request('https://bookward.test/account?/changePassword', {
					method: 'POST',
					body: forcedForm
				}),
				cookies: { set: vi.fn() },
				locals: forcedLocals,
				url: new URL('https://bookward.test/account?force_password_change=1&next=%2Fadmin'),
				getClientAddress: () => '198.51.100.7'
			} as never)
		).rejects.toMatchObject({
			status: 303,
			location: '/admin'
		});
		expect(forcedLocals.user.must_change_password).toBe(false);

		engine.mockResolvedValueOnce({ session_token: 'standard-rotated', max_age: 3600 });
		const standardForm = new FormData();
		standardForm.set('current_password', currentCandidate);
		standardForm.set('new_password', nextCandidate);
		standardForm.set('confirm_password', nextCandidate);
		const standardResult = await actions.changePassword({
			request: new Request('https://bookward.test/account?/changePassword', {
				method: 'POST',
				body: standardForm
			}),
			cookies: { set: vi.fn() },
			locals: {
				user: {
					id: 'normal-1',
					username: 'normal',
					role: 'user',
					profile_id: 'normal-profile',
					must_change_password: false
				}
			},
			url: new URL('https://bookward.test/account'),
			getClientAddress: () => '198.51.100.7'
		} as never);
		expect(standardResult).toEqual({ formId: 'changePassword', message: 'Password updated.' });
		assertNoPasswordEcho(standardResult, currentCandidate, nextCandidate);
	});

	it('validates, rate-limits, and completes confirmReauth via POST /auth/reauth without echoing passwords', async () => {
		const emptyForm = new FormData();
		const missingPassword = await actions.confirmReauth!({
			request: new Request('https://bookward.test/account?/confirmReauth', {
				method: 'POST',
				body: emptyForm
			}),
			getClientAddress: () => '198.51.100.88'
		} as never);
		expect(missingPassword).toMatchObject({
			status: 400,
			data: {
				formId: 'confirmReauth',
				error: true,
				fieldErrors: { current_password: 'Enter your current password.' }
			}
		});
		expect(engine).not.toHaveBeenCalled();

		const candidate = makeLongInput();
		engine.mockRejectedValueOnce(new EngineError('Current password is incorrect', 401));
		const wrongForm = new FormData();
		wrongForm.set('current_password', candidate);
		const wrongResult = await actions.confirmReauth!({
			request: new Request('https://bookward.test/account?/confirmReauth', {
				method: 'POST',
				body: wrongForm
			}),
			getClientAddress: () => '198.51.100.88'
		} as never);
		expect(wrongResult).toMatchObject({
			status: 401,
			data: {
				formId: 'confirmReauth',
				error: true,
				fieldErrors: { current_password: 'Current password is incorrect' }
			}
		});
		assertNoPasswordEcho(wrongResult, candidate);

		const setHeaders = vi.fn();
		engine.mockRejectedValueOnce(
			new EngineError('Too many failed password attempts.', 429, 300)
		);
		const rateLimitedForm = new FormData();
		rateLimitedForm.set('current_password', candidate);
		const rateLimitedResult = await actions.confirmReauth!({
			request: new Request('https://bookward.test/account?/confirmReauth', {
				method: 'POST',
				body: rateLimitedForm
			}),
			setHeaders,
			getClientAddress: () => '198.51.100.88'
		} as never);
		expect(setHeaders).toHaveBeenCalledWith({ 'retry-after': '300' });
		expect(rateLimitedResult).toMatchObject({
			status: 429,
			data: {
				formId: 'confirmReauth',
				error: true,
				rateLimited: true,
				retryAfterSeconds: 300,
				message: expect.stringContaining('Wait 5 minutes')
			}
		});
		assertNoPasswordEcho(rateLimitedResult, candidate);

		engine.mockResolvedValueOnce({
			verified: true,
			enrollment_verified: true,
			recent_auth_verified: true
		});
		const validForm = new FormData();
		validForm.set('current_password', candidate);
		const okResult = await actions.confirmReauth!({
			request: new Request('https://bookward.test/account?/confirmReauth', {
				method: 'POST',
				body: validForm
			}),
			getClientAddress: () => '198.51.100.88'
		} as never);
		expect(okResult).toEqual({
			formId: 'confirmReauth',
			message: 'Password confirmed for the next 10 minutes.'
		});
		expect(engine).toHaveBeenLastCalledWith('/auth/reauth', {
			method: 'POST',
			body: JSON.stringify({ current_password: candidate })
		});
	});

	it('updates and clears display_name via updateProfile without rotating sessions and syncs locals.user', async () => {
		const overlongForm = new FormData();
		overlongForm.set('display_name', 'x'.repeat(161));
		const overlong = await actions.updateProfile!({
			request: new Request('https://bookward.test/account?/updateProfile', {
				method: 'POST',
				body: overlongForm
			}),
			locals: {},
			setHeaders: vi.fn()
		} as never);
		expect(overlong).toMatchObject({
			status: 400,
			data: {
				formId: 'updateProfile',
				error: true,
				fieldErrors: { display_name: 'Use 160 characters or fewer.' }
			}
		});
		expect(engine).not.toHaveBeenCalled();

		const locals = {
			user: {
				id: 'u-1',
				profile_id: 'prof-1',
				username: 'alice',
				has_local_username: true,
				display_name: 'Old Name',
				role: 'user' as const,
				must_change_password: false
			}
		};
		engine.mockResolvedValueOnce({
			updated: true,
			display_name: 'Alice Wonder',
			profile_display_name: 'Alice Wonder'
		});
		const saveForm = new FormData();
		saveForm.set('display_name', '  Alice Wonder  ');
		const saved = await actions.updateProfile!({
			request: new Request('https://bookward.test/account?/updateProfile', {
				method: 'POST',
				body: saveForm
			}),
			locals,
			setHeaders: vi.fn()
		} as never);
		expect(saved).toEqual({
			formId: 'updateProfile',
			message: 'Display name updated.'
		});
		expect(locals.user.display_name).toBe('Alice Wonder');

		engine.mockResolvedValueOnce({
			updated: true,
			display_name: '',
			profile_display_name: 'alice'
		});
		const clearForm = new FormData();
		clearForm.set('display_name', '   ');
		const cleared = await actions.updateProfile!({
			request: new Request('https://bookward.test/account?/updateProfile', {
				method: 'POST',
				body: clearForm
			}),
			locals,
			setHeaders: vi.fn()
		} as never);
		expect(cleared).toEqual({
			formId: 'updateProfile',
			message: 'Display name cleared.'
		});
		expect(locals.user.display_name).toBe('');
	});

	it('validates, maps 409/429 errors, rotates sessions, and never echoes passwords in changeUsername', async () => {
		const candidate = makeLongInput();
		const reservedForm = new FormData();
		reservedForm.set('username', 'oidc:reserved');
		reservedForm.set('current_password', candidate);
		const reserved = await actions.changeUsername!({
			request: new Request('https://bookward.test/account?/changeUsername', {
				method: 'POST',
				body: reservedForm
			}),
			cookies: { set: vi.fn() },
			locals: { user: { username: 'alice' } },
			url: new URL('https://bookward.test/account')
		} as never);
		expect(reserved).toMatchObject({
			status: 400,
			data: {
				formId: 'changeUsername',
				error: true,
				fieldErrors: { username: "Usernames cannot start with 'oidc:'." },
				values: { username: 'oidc:reserved' }
			}
		});
		assertNoPasswordEcho(reserved, candidate);
		expect(engine).not.toHaveBeenCalled();

		engine.mockRejectedValueOnce(new EngineError('That username is already in use', 409));
		const conflictForm = new FormData();
		conflictForm.set('username', 'bob');
		conflictForm.set('current_password', candidate);
		const conflict = await actions.changeUsername!({
			request: new Request('https://bookward.test/account?/changeUsername', {
				method: 'POST',
				body: conflictForm
			}),
			cookies: { set: vi.fn() },
			locals: { user: { username: 'alice' } },
			url: new URL('https://bookward.test/account'),
			getClientAddress: () => '198.51.100.44'
		} as never);
		expect(conflict).toMatchObject({
			status: 409,
			data: {
				formId: 'changeUsername',
				error: true,
				fieldErrors: { username: 'That username is already in use' },
				values: { username: 'bob' }
			}
		});
		assertNoPasswordEcho(conflict, candidate);

		const setHeaders = vi.fn();
		engine.mockRejectedValueOnce(new EngineError('Too many failed password attempts.', 429, 420));
		const lockForm = new FormData();
		lockForm.set('username', 'alicia');
		lockForm.set('current_password', candidate);
		const locked = await actions.changeUsername!({
			request: new Request('https://bookward.test/account?/changeUsername', {
				method: 'POST',
				body: lockForm
			}),
			cookies: { set: vi.fn() },
			locals: { user: { username: 'alice' } },
			url: new URL('https://bookward.test/account'),
			setHeaders,
			getClientAddress: () => '198.51.100.44'
		} as never);
		expect(setHeaders).toHaveBeenCalledWith({ 'retry-after': '420' });
		expect(locked).toMatchObject({
			status: 429,
			data: {
				formId: 'changeUsername',
				rateLimited: true,
				retryAfterSeconds: 420,
				values: { username: 'alicia' }
			}
		});
		assertNoPasswordEcho(locked, candidate);

		const cookiesSet = vi.fn();
		const locals = {
			user: {
				id: 'u-1',
				profile_id: 'prof-1',
				username: 'alice',
				has_local_username: true,
				display_name: '',
				role: 'user' as const,
				must_change_password: false
			}
		};
		engine.mockResolvedValueOnce({
			changed: true,
			session_token: 'renamed-session-token',
			max_age: 7200,
			username: 'alicia',
			has_local_username: true,
			display_name: ''
		});
		const validForm = new FormData();
		validForm.set('username', 'alicia');
		validForm.set('current_password', candidate);
		await withSessionToken('prior-session', async () => {
			const ok = await actions.changeUsername!({
				request: new Request('https://bookward.test/account?/changeUsername', {
					method: 'POST',
					body: validForm
				}),
				cookies: { set: cookiesSet },
				locals,
				url: new URL('https://bookward.test/account'),
				getClientAddress: () => '198.51.100.44'
			} as never);
			expect(ok).toEqual({
				formId: 'changeUsername',
				message: 'Username updated.'
			});
			expect(currentSessionToken()).toBe('renamed-session-token');
			expect(locals.user.username).toBe('alicia');
		});
		expect(cookiesSet).toHaveBeenCalledWith(
			'bookward_session',
			'renamed-session-token',
			expect.objectContaining({ maxAge: 7200, path: '/' })
		);

		// Enrolling a local username on an SSO account via changePassword syncs locals.user.display_name
		const ssoLocals = {
			user: {
				id: 'sso-1',
				profile_id: 'sso-prof',
				username: 'oidc:opaque',
				has_local_username: false,
				display_name: 'SSO user',
				role: 'user' as const,
				must_change_password: false
			}
		};
		engine.mockResolvedValueOnce({
			changed: true,
			session_token: 'enrolled-session',
			max_age: 3600,
			username: 'alice',
			has_local_username: true,
			display_name: 'alice'
		});
		const enrollForm = new FormData();
		const enrollCred = makeLongInput();
		enrollForm.set('username', 'alice');
		enrollForm.set('new_password', enrollCred);
		enrollForm.set('confirm_password', enrollCred);
		await actions.changePassword!({
			request: new Request('https://bookward.test/account?/changePassword', {
				method: 'POST',
				body: enrollForm
			}),
			cookies: { set: vi.fn() },
			locals: ssoLocals,
			url: new URL('https://bookward.test/account')
		} as never);
		expect(ssoLocals.user.username).toBe('alice');
		expect(ssoLocals.user.has_local_username).toBe(true);
		expect(ssoLocals.user.display_name).toBe('alice');
	});
});
