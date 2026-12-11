import { describe, expect, it } from 'vitest';
import { render } from 'svelte/server';
import { DEFAULT_MODE, DEFAULT_THEME, getThemeColor } from '#lib/theme.js';
import SetupPasswordPage from './+page.svelte';

const baseTheme = {
	user: null,
	theme: DEFAULT_THEME,
	mode: DEFAULT_MODE,
	themeCss: null,
	themeColor: getThemeColor(DEFAULT_THEME, 'dark')
} as const;

describe('/setup-password/[token] SSR', () => {
	it('renders confirmed password inputs with visibility toggles for a valid invite link', () => {
		const { body } = render(SetupPasswordPage, {
			props: {
				data: {
					...baseTheme,
					status: 'valid',
					username: 'maya',
					display_name: 'Maya Reader',
					purpose: 'invite',
					expires_at: '2026-12-08T18:00:00+00:00'
				},
				form: null
			}
		});

		expect(body).toContain('Set your password');
		expect(body).toContain('maya');
		expect(body).toContain('name="password"');
		expect(body).toContain('name="confirm_password"');
		expect(body).toContain('aria-label="Show new password"');
		expect(body).toContain('aria-label="Show confirm password"');
		expect(body).toContain('Dec 8, 2026, 6:00 PM UTC');
	});

	it('renders a clear expired error state with a link back to sign in', () => {
		const { body } = render(SetupPasswordPage, {
			props: {
				data: {
					...baseTheme,
					status: 'expired',
					message: 'This setup link has expired. Ask an administrator for a new link.'
				},
				form: null
			}
		});

		expect(body).toContain('This setup link has expired');
		expect(body).toContain('Go to sign in');
		expect(body).toContain('href="/login"');
		expect(body).not.toContain('name="password"');
	});

	it('transitions to unavailable recovery view when POST returns form.tokenStatus', () => {
		const { body } = render(SetupPasswordPage, {
			props: {
				data: {
					...baseTheme,
					status: 'valid',
					username: 'maya',
					display_name: 'Maya Reader',
					purpose: 'invite',
					expires_at: '2026-12-08T18:00:00+00:00'
				},
				form: {
					formId: 'setupPassword',
					error: true,
					tokenStatus: 'revoked',
					message: 'This setup link was revoked by an administrator.',
					fieldErrors: {}
				} as never
			}
		});

		expect(body).toContain('This setup link was revoked');
		expect(body).toContain('This setup link was revoked by an administrator.');
		expect(body).toContain('Go to sign in');
		expect(body).not.toContain('name="password"');
	});

	it('transitions to Too many attempts recovery view when POST returns form.rateLimited', () => {
		const { body } = render(SetupPasswordPage, {
			props: {
				data: {
					...baseTheme,
					status: 'valid',
					username: 'maya',
					display_name: 'Maya Reader',
					purpose: 'invite',
					expires_at: '2026-12-08T18:00:00+00:00'
				},
				form: {
					formId: 'setupPassword',
					error: true,
					rateLimited: true,
					retryAfterSeconds: 420,
					message: 'Too many setup link attempts from this address. Wait 7 minutes before trying again.',
					fieldErrors: {}
				} as never
			}
		});

		expect(body).toContain('Too many attempts');
		expect(body).toContain('Wait for the cooldown window to pass');
		expect(body).toContain('Go to sign in');
		expect(body).not.toContain('name="password"');
	});

	it('renders active-session warning banner and confirm_session_switch checkbox when signed in as another user', () => {
		const { body } = render(SetupPasswordPage, {
			props: {
				data: {
					...baseTheme,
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
				},
				form: null
			}
		});

		expect(body).toContain('You are currently signed in as');
		expect(body).toContain('alex');
		expect(body).toContain('Alex Rivera');
		expect(body).toContain('name="confirm_session_switch"');
		expect(body).toContain('Sign out alex and sign in as maya');
	});
});
