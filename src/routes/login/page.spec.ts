import { describe, expect, it } from 'vitest';
import { render } from 'svelte/server';
import { DEFAULT_MODE, DEFAULT_THEME, getThemeColor } from '#lib/theme.js';
import { SELF_DELETE_DEFERRED_MESSAGE } from '#lib/server/engine.js';
import LoginPage from './+page.svelte';

const layoutThemeData = {
	user: null,
	theme: DEFAULT_THEME,
	mode: DEFAULT_MODE,
	themeCss: null,
	themeColor: getThemeColor(DEFAULT_THEME, 'dark')
} as const;

describe('login page SSR', () => {
	it('renders account deletion and deferred cleanup status notices on sign-in', () => {
		const cleanupRender = render(LoginPage, {
			props: {
				data: {
					...layoutThemeData,
					setup_required: false,
					local_login_enabled: true,
					oidc_enabled: false,
					next: '/',
					auto_sso: false,
					manual_login: true,
					error: '',
					notice: SELF_DELETE_DEFERRED_MESSAGE
				},
				form: null
			}
		});
		expect(cleanupRender.body).toContain('role="status"');
		expect(cleanupRender.body).toContain(SELF_DELETE_DEFERRED_MESSAGE);

		const deletedRender = render(LoginPage, {
			props: {
				data: {
					...layoutThemeData,
					setup_required: false,
					local_login_enabled: true,
					oidc_enabled: false,
					next: '/',
					auto_sso: false,
					manual_login: true,
					error: '',
					notice: 'Your account was deleted.'
				},
				form: null
			}
		});
		expect(deletedRender.body).toContain('role="status"');
		expect(deletedRender.body).toContain('Your account was deleted.');
	});

	it('renders an optional Display name input on first-time setup and omits it on regular sign-in', () => {
		const setupRender = render(LoginPage, {
			props: {
				data: {
					...layoutThemeData,
					setup_required: true,
					local_login_enabled: true,
					oidc_enabled: false,
					next: '/',
					auto_sso: false,
					manual_login: false,
					error: '',
					notice: ''
				},
				form: null
			}
		});
		expect(setupRender.body).toContain('action="?/setup"');
		expect(setupRender.body).toContain('id="setup-display-name"');
		expect(setupRender.body).toContain('name="display_name"');
		expect(setupRender.body).toContain('Optional — defaults to your username.');

		const loginRender = render(LoginPage, {
			props: {
				data: {
					...layoutThemeData,
					setup_required: false,
					local_login_enabled: true,
					oidc_enabled: false,
					next: '/',
					auto_sso: false,
					manual_login: true,
					error: '',
					notice: ''
				},
				form: null
			}
		});
		expect(loginRender.body).not.toContain('id="setup-display-name"');
	});

	it('renders OIDC recovery InlineAlert banner while keeping local password sign-in available', () => {
		const recoveryMessage =
			'The SSO callback URL must use HTTPS. Update AFTERWORD_PUBLIC_URL or set OIDC_REDIRECT_URI to an https:// URL, or sign in below with your local password.';
		const { body } = render(LoginPage, {
			props: {
				data: {
					...layoutThemeData,
					setup_required: false,
					local_login_enabled: true,
					oidc_enabled: true,
					next: '/account',
					auto_sso: true,
					manual_login: false,
					error: recoveryMessage,
					error_tone: 'error',
					notice: ''
				},
				form: null
			}
		});
		expect(body).toContain('role="alert"');
		expect(body).toContain(recoveryMessage);
		expect(body).toContain('name="username"');
		expect(body).toContain('name="password"');
		expect(body).toContain('Continue with single sign-on');
	});
});
