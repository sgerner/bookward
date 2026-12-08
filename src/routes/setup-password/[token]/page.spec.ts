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
});
