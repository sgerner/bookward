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
});
